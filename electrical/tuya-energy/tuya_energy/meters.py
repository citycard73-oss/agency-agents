"""Turn raw Tuya datapoints into physical readings.

Tuya meters report integers that must be divided by a per-datapoint scale
(published in the device specification), and some models pack voltage,
current and power into a single base64 `phase_x` blob instead.  This module
normalises both shapes into a single `MeterReading`.
"""

from __future__ import annotations

import base64
import json
from dataclasses import asdict, dataclass, field
from typing import Any

# Canonical field <- datapoint codes seen on RV3 / Tuya DIN-rail meters.
CODE_ALIASES: dict[str, tuple[str, ...]] = {
    "voltage": ("cur_voltage", "voltage_current", "volt_cur", "voltage"),
    "current": ("cur_current", "current", "electric_current"),
    "power": ("cur_power", "power", "active_power", "power_current"),
    "energy_total": (
        "add_ele",
        "total_forward_energy",
        "forward_energy_total",
        "energy_forward",
        "total_power",
        "electricity_total",
    ),
    "frequency": ("frequency", "freq", "cur_frequency"),
    "power_factor": ("power_factor", "powerfactor"),
    "temperature": ("temp_current", "temperature", "temp_value"),
    "switch": ("switch", "switch_1", "switch_prepayment", "relay_status"),
}

# Fallback scales for firmwares whose specification endpoint is unavailable.
FALLBACK_SCALE: dict[str, float] = {
    "voltage": 0.1,      # decivolts -> V
    "current": 0.001,    # milliamps -> A
    "power": 0.1,        # deciwatts -> W
    "energy_total": 0.01,  # 10 Wh steps -> kWh
    "frequency": 0.01,
    "power_factor": 0.01,
    "temperature": 0.1,
}

UNITS = {
    "voltage": "V",
    "current": "A",
    "power": "W",
    "energy_total": "kWh",
    "frequency": "Hz",
    "power_factor": "",
    "temperature": "°C",
}

# Protection thresholds exposed by the RELEON RV3 (voltage/current relay).
PROTECTION_CODES = (
    "over_voltage_set",
    "under_voltage_set",
    "over_current_set",
    "overvoltage_threshold",
    "undervoltage_threshold",
    "overcurrent_threshold",
    "temp_threshold",
    "leakage_threshold",
)


@dataclass
class MeterReading:
    device_id: str
    ts: int
    voltage: float | None = None
    current: float | None = None
    power: float | None = None
    energy_total: float | None = None
    frequency: float | None = None
    power_factor: float | None = None
    temperature: float | None = None
    switch: bool | None = None
    online: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        parts = []
        for key in ("voltage", "current", "power", "energy_total"):
            value = getattr(self, key)
            if value is not None:
                parts.append(f"{value:.2f}{UNITS[key]}")
        if self.switch is not None:
            parts.append("ON" if self.switch else "OFF")
        return "  ".join(parts) if parts else "нет данных"


def parse_specification(spec: dict[str, Any]) -> dict[str, float]:
    """Map datapoint code -> multiplier, derived from the device spec."""
    scales: dict[str, float] = {}
    for group in ("status", "functions"):
        for item in spec.get(group, []) or []:
            code = item.get("code")
            if not code:
                continue
            values = item.get("values")
            if isinstance(values, str):
                try:
                    values = json.loads(values or "{}")
                except json.JSONDecodeError:
                    values = {}
            if isinstance(values, dict) and "scale" in values:
                try:
                    scales[code] = 10 ** -int(values["scale"])
                except (TypeError, ValueError):
                    continue
    return scales


def decode_phase(value: str) -> dict[str, float]:
    """Decode a Tuya `phase_x` blob: 2B voltage (0.1V), 3B current (mA), 3B power (W)."""
    try:
        blob = base64.b64decode(value)
    except (ValueError, TypeError):
        return {}
    if len(blob) < 8:
        return {}
    return {
        "voltage": int.from_bytes(blob[0:2], "big") / 10,
        "current": int.from_bytes(blob[2:5], "big") / 1000,
        "power": float(int.from_bytes(blob[5:8], "big")),
    }


def _canonical(code: str) -> str | None:
    for canonical, aliases in CODE_ALIASES.items():
        if code in aliases:
            return canonical
    return None


def normalize(
    device_id: str,
    status: list[dict[str, Any]],
    scales: dict[str, float] | None = None,
    ts: int | None = None,
    online: bool | None = None,
) -> MeterReading:
    """Build a reading from a `/devices/{id}/status` response."""
    import time as _time

    scales = scales or {}
    reading = MeterReading(device_id=device_id, ts=ts or int(_time.time()), online=online)

    for item in status:
        code = item.get("code")
        value = item.get("value")
        if code is None:
            continue
        reading.raw[code] = value

        if code.startswith("phase_") and isinstance(value, str):
            for key, decoded in decode_phase(value).items():
                if getattr(reading, key) is None:
                    setattr(reading, key, decoded)
            continue

        canonical = _canonical(code)
        if canonical is None:
            continue

        if canonical == "switch":
            reading.switch = bool(value)
            continue

        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue

        scale = scales.get(code, FALLBACK_SCALE.get(canonical, 1.0))
        if getattr(reading, canonical) is None:
            setattr(reading, canonical, round(float(value) * scale, 4))

    return reading


def protection_settings(status: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract over/under-voltage and over-current thresholds if reported."""
    return {
        item["code"]: item.get("value")
        for item in status
        if item.get("code") in PROTECTION_CODES
    }


def is_energy_meter(device: dict[str, Any], status: list[dict[str, Any]] | None = None) -> bool:
    """Heuristic: a device is a meter if it reports power/voltage datapoints."""
    category = (device.get("category") or "").lower()
    if category in {"zndb", "dlq", "wnykq"}:  # smart meter / breaker categories
        return True
    codes = {item.get("code") for item in (status or [])}
    interesting = set()
    for canonical in ("voltage", "current", "power", "energy_total"):
        interesting.update(CODE_ALIASES[canonical])
    return bool(codes & interesting) or any(str(c).startswith("phase_") for c in codes)
