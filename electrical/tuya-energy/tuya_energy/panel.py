"""Panel map: which meter feeds which line, and its per-line limits.

The map lives in a hand-edited TOML file (``panel.toml``) so a device id
means something in reports: "Кухня · розетки, C16" instead of "bfa1…c7".
Entries match by device id when it is known, otherwise by a substring of
the name shown in the Smart Life app.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

DEFAULT_FILENAMES = ("panel.toml", "../panel.toml")

# Sane envelope for a 230 V line: GOST 29322 allows 230 V ±10 %.
DEFAULT_LIMITS = {
    "voltage_min": 198.0,
    "voltage_max": 253.0,
    "current_max": None,
    "power_max": None,
    "offline_after": 600,
}


@dataclass(frozen=True)
class Limits:
    voltage_min: float | None = DEFAULT_LIMITS["voltage_min"]
    voltage_max: float | None = DEFAULT_LIMITS["voltage_max"]
    current_max: float | None = None
    power_max: float | None = None
    offline_after: int | None = 600

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, base: "Limits | None" = None) -> "Limits":
        base = base or cls()
        if not data:
            return base
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return replace(base, **known)


ROLE_LINE = "line"    # обычная отходящая линия, входит в общий расход
ROLE_MAIN = "main"    # ввод: считает то же, что линии вместе — в сумму не берём
ROLE_IGNORE = "ignore"  # не электрика (полив и прочее)

PHASES = ("L1", "L2", "L3")


@dataclass(frozen=True)
class PanelEntry:
    device_id: str | None = None
    match: str | None = None
    label: str | None = None
    room: str | None = None
    line: str | None = None
    breaker: str | None = None
    load: str | None = None
    phase: str | None = None
    role: str = ROLE_LINE
    notes: str | None = None
    limits: Limits = field(default_factory=Limits)

    def describe(self, fallback: str) -> str:
        """Human label for reports: room + line when known, else the app name."""
        parts = [p for p in (self.room, self.line or self.label) if p]
        return " · ".join(parts) if parts else (self.label or fallback)


class Panel:
    """All panel entries, plus the defaults they inherit."""

    def __init__(self, entries: list[PanelEntry], defaults: Limits | None = None) -> None:
        self.entries = entries
        self.defaults = defaults or Limits()

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Panel":
        """Load the map, or return an empty one when no file is configured."""
        candidates = []
        if path:
            candidates.append(Path(path))
        elif env_path := os.environ.get("TUYA_PANEL"):
            candidates.append(Path(env_path))
        else:
            candidates.extend(Path(name) for name in DEFAULT_FILENAMES)

        for candidate in candidates:
            if candidate.is_file():
                return cls.parse(tomllib.loads(candidate.read_text(encoding="utf-8")))
        return cls([])

    @classmethod
    def parse(cls, data: dict[str, Any]) -> "Panel":
        defaults = Limits.from_dict((data.get("defaults") or {}).get("limits"))
        entries = []
        for raw in data.get("device", []) or []:
            entries.append(
                PanelEntry(
                    device_id=raw.get("id"),
                    match=raw.get("match"),
                    label=raw.get("label"),
                    room=raw.get("room"),
                    line=raw.get("line"),
                    breaker=raw.get("breaker"),
                    load=raw.get("load"),
                    phase=(raw.get("phase") or "").upper() or None,
                    role=(raw.get("role") or ROLE_LINE).lower(),
                    notes=raw.get("notes"),
                    limits=Limits.from_dict(raw.get("limits"), base=defaults),
                )
            )
        return cls(entries, defaults)

    def entry_for(self, device_id: str, name: str | None = None) -> PanelEntry | None:
        for entry in self.entries:
            if entry.device_id and entry.device_id == device_id:
                return entry
        lowered = (name or "").lower()
        if lowered:
            for entry in self.entries:
                if entry.match and entry.match.lower() in lowered:
                    return entry
        return None

    def role_for(self, device_id: str, name: str | None = None) -> str:
        entry = self.entry_for(device_id, name)
        return entry.role if entry else ROLE_LINE

    def phase_for(self, device_id: str, name: str | None = None) -> str | None:
        entry = self.entry_for(device_id, name)
        return entry.phase if entry else None

    def counts_toward_total(self, device_id: str, name: str | None = None) -> bool:
        """Only outgoing lines add up; the main meter measures the same energy."""
        return self.role_for(device_id, name) == ROLE_LINE

    def short_label_for(self, device_id: str, name: str | None = None) -> str:
        """Just the line, for legends where the room prefix repeats on every entry."""
        entry = self.entry_for(device_id, name)
        if not entry:
            return name or device_id
        short = entry.line or entry.label or entry.load or entry.room or name or device_id
        return f"{entry.phase} · {short}" if entry.phase else short

    def limits_for(self, device_id: str, name: str | None = None) -> Limits:
        entry = self.entry_for(device_id, name)
        return entry.limits if entry else self.defaults

    def label_for(self, device_id: str, name: str | None = None) -> str:
        entry = self.entry_for(device_id, name)
        fallback = name or device_id
        return entry.describe(fallback) if entry else fallback

    def __len__(self) -> int:
        return len(self.entries)
