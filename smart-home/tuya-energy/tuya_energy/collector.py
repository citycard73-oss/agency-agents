"""Polling logic: discover meters, read them, persist, control the relay."""

from __future__ import annotations

import logging
import time
from typing import Any, Iterable

from .client import TuyaApiError, TuyaClient
from .meters import (
    CODE_ALIASES,
    MeterReading,
    is_energy_meter,
    normalize,
    parse_specification,
    protection_settings,
)
from .storage import Storage

log = logging.getLogger("tuya_energy")

SWITCH_CODES = CODE_ALIASES["switch"]


class EnergyCollector:
    def __init__(self, client: TuyaClient, storage: Storage) -> None:
        self.client = client
        self.storage = storage
        self._scales: dict[str, dict[str, float]] = {}

    # -- discovery --------------------------------------------------------
    def discover(self, uid: str | None = None, meters_only: bool = False) -> list[dict[str, Any]]:
        devices = self.client.list_devices(uid=uid)
        if meters_only:
            kept = []
            for device in devices:
                device_id = device.get("id") or device.get("device_id")
                status = device.get("status")
                if status is None and device_id:
                    try:
                        status = self.client.status(device_id)
                    except TuyaApiError as exc:
                        log.warning("status unavailable for %s: %s", device_id, exc)
                        status = []
                if is_energy_meter(device, status):
                    kept.append(device)
            devices = kept
        self.storage.upsert_devices(devices)
        return devices

    def scales(self, device_id: str) -> dict[str, float]:
        """Per-device datapoint scales, fetched once and cached."""
        if device_id not in self._scales:
            try:
                self._scales[device_id] = parse_specification(self.client.specification(device_id))
            except TuyaApiError as exc:
                log.warning("specification unavailable for %s: %s", device_id, exc)
                self._scales[device_id] = {}
        return self._scales[device_id]

    # -- reading ----------------------------------------------------------
    def read(self, device_id: str, online: bool | None = None) -> MeterReading:
        status = self.client.status(device_id)
        return normalize(device_id, status, scales=self.scales(device_id), online=online)

    def protection(self, device_id: str) -> dict[str, Any]:
        return protection_settings(self.client.status(device_id))

    def poll_once(self, device_ids: Iterable[str], persist: bool = True) -> list[MeterReading]:
        readings: list[MeterReading] = []
        for device_id in device_ids:
            try:
                reading = self.read(device_id)
            except (TuyaApiError, OSError) as exc:
                log.error("read failed for %s: %s", device_id, exc)
                continue
            if persist:
                self.storage.add_reading(reading)
            readings.append(reading)
        return readings

    def watch(
        self,
        device_ids: list[str],
        interval: int = 30,
        max_cycles: int | None = None,
        on_reading: Any | None = None,
    ) -> int:
        """Poll every `interval` seconds until interrupted or `max_cycles` done."""
        cycles = 0
        backoff = interval
        while max_cycles is None or cycles < max_cycles:
            started = time.time()
            try:
                readings = self.poll_once(device_ids)
                backoff = interval
            except Exception as exc:  # network storms must not kill the daemon
                log.error("poll cycle failed: %s; retrying in %ss", exc, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 600)
                continue

            if on_reading:
                for reading in readings:
                    on_reading(reading)

            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            time.sleep(max(0.0, interval - (time.time() - started)))
        return cycles

    # -- control ----------------------------------------------------------
    def switch_code(self, device_id: str) -> str:
        """Find the writable datapoint that toggles the relay."""
        try:
            spec = self.client.specification(device_id)
        except TuyaApiError:
            spec = {}
        functions = {f.get("code") for f in spec.get("functions", []) or []}
        for code in SWITCH_CODES:
            if code in functions:
                return code
        codes = {item.get("code") for item in self.client.status(device_id)}
        for code in SWITCH_CODES:
            if code in codes:
                return code
        raise TuyaApiError("no_switch", f"device {device_id} exposes no switch datapoint", "/commands")

    def set_switch(self, device_id: str, on: bool) -> bool:
        code = self.switch_code(device_id)
        result = self.client.send_commands(device_id, [{"code": code, "value": bool(on)}])
        return bool(result)
