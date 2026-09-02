"""Local polling over the LAN via tinytuya — a fallback when the cloud is down.

`tinytuya wizard` writes a `devices.json` that carries each device's
`local_key`, its IP and the datapoint mapping (dp id -> code).  This module
turns that file plus tinytuya into something shaped like `TuyaClient`, so the
collector, storage and alerting stay unchanged.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("tuya_energy.local")

DEFAULT_DEVICES_FILE = "devices.json"
DEFAULT_VERSION = 3.3


class LocalError(RuntimeError):
    """Raised when local polling is impossible (no tinytuya, no key, no route)."""


class LocalDeviceBook:
    """The `devices.json` produced by `tinytuya wizard`/`tinytuya scan`."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.entries = entries
        self._by_id = {e.get("id"): e for e in entries if e.get("id")}

    @classmethod
    def load(cls, path: str | Path = DEFAULT_DEVICES_FILE) -> "LocalDeviceBook":
        file = Path(path)
        if not file.is_file():
            raise LocalError(
                f"{file} не найден. Собери его командой `python -m tinytuya wizard` "
                "— она заберёт local_key устройств из твоего же проекта на iot.tuya.com."
            )
        data = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("devices", [])
        return cls(list(data))

    def get(self, device_id: str) -> dict[str, Any]:
        entry = self._by_id.get(device_id)
        if not entry:
            raise LocalError(f"устройство {device_id} отсутствует в devices.json")
        if not entry.get("key"):
            raise LocalError(f"у устройства {device_id} нет local_key в devices.json")
        return entry

    def devices(self) -> list[dict[str, Any]]:
        return [
            {
                "id": e.get("id"),
                "name": e.get("name"),
                "category": e.get("category"),
                "product_name": e.get("product_name"),
                "ip": e.get("ip"),
                "online": bool(e.get("ip")),
            }
            for e in self.entries
            if e.get("id")
        ]

    def code_map(self, device_id: str) -> dict[str, str]:
        """dp id -> datapoint code, from the mapping tinytuya stored."""
        mapping = self.get(device_id).get("mapping") or {}
        return {str(dp): meta.get("code", str(dp)) for dp, meta in mapping.items() if isinstance(meta, dict)}

    def scales(self, device_id: str) -> dict[str, float]:
        """Datapoint code -> multiplier, same shape as the cloud specification."""
        mapping = self.get(device_id).get("mapping") or {}
        scales: dict[str, float] = {}
        for meta in mapping.values():
            if not isinstance(meta, dict):
                continue
            code, values = meta.get("code"), meta.get("values")
            if isinstance(values, str):
                try:
                    values = json.loads(values or "{}")
                except json.JSONDecodeError:
                    values = {}
            if code and isinstance(values, dict) and "scale" in values:
                try:
                    scales[code] = 10 ** -int(values["scale"])
                except (TypeError, ValueError):
                    continue
        return scales


class LocalClient:
    """Drop-in replacement for TuyaClient that talks to devices on the LAN."""

    def __init__(self, book: LocalDeviceBook, connector: Any | None = None) -> None:
        self.book = book
        self._connector = connector
        self._devices: dict[str, Any] = {}

    def _connect(self, device_id: str) -> Any:
        if device_id in self._devices:
            return self._devices[device_id]
        entry = self.book.get(device_id)
        if not entry.get("ip"):
            raise LocalError(f"неизвестен IP устройства {device_id}; запусти `python -m tinytuya scan`")

        connector = self._connector
        if connector is None:
            try:
                import tinytuya  # noqa: PLC0415 - optional dependency
            except ImportError as exc:
                raise LocalError("нужен пакет tinytuya: pip install tinytuya") from exc
            connector = tinytuya.OutletDevice

        device = connector(entry["id"], entry["ip"], entry["key"])
        version = entry.get("version") or DEFAULT_VERSION
        if hasattr(device, "set_version"):
            device.set_version(float(version))
        self._devices[device_id] = device
        return device

    # -- TuyaClient-compatible surface -------------------------------------
    def list_devices(self, uid: str | None = None, page_size: int = 100) -> list[dict[str, Any]]:
        return self.book.devices()

    def status(self, device_id: str) -> list[dict[str, Any]]:
        payload = self._connect(device_id).status() or {}
        if "Error" in payload:
            raise LocalError(f"{device_id}: {payload.get('Error')}")
        codes = self.book.code_map(device_id)
        return [
            {"code": codes.get(str(dp), str(dp)), "value": value}
            for dp, value in (payload.get("dps") or {}).items()
        ]

    def specification(self, device_id: str) -> dict[str, Any]:
        mapping = self.book.get(device_id).get("mapping") or {}
        status = [
            {"code": meta.get("code"), "values": meta.get("values", "{}")}
            for meta in mapping.values()
            if isinstance(meta, dict) and meta.get("code")
        ]
        return {"status": status, "functions": status}

    def send_commands(self, device_id: str, commands: list[dict[str, Any]]) -> Any:
        device = self._connect(device_id)
        codes = {code: dp for dp, code in self.book.code_map(device_id).items()}
        for command in commands:
            dp = codes.get(command["code"])
            if dp is None:
                raise LocalError(f"датапоинт {command['code']} не найден в mapping для {device_id}")
            device.set_value(int(dp), command["value"])
        return True
