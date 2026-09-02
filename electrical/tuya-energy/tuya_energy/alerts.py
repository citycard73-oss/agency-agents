"""Alert rules over meter readings, plus notification delivery.

Rules fire on the values the RV3 already protects against — voltage out of
the allowed corridor, current above the line rating — and on the case the
relay itself cannot report: the meter going silent.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Iterable, Protocol

import requests

from .meters import MeterReading
from .panel import Limits, Panel
from .storage import Storage

log = logging.getLogger("tuya_energy.alerts")

DEFAULT_COOLDOWN = 900  # seconds before the same rule fires again for a device

RULE_TITLES = {
    "voltage_low": "Просадка напряжения",
    "voltage_high": "Повышенное напряжение",
    "current_high": "Превышение тока",
    "power_high": "Превышение мощности",
    "offline": "Счётчик не отвечает",
    "relay_off": "Реле выключено",
}


@dataclass
class Alert:
    device_id: str
    rule: str
    severity: str  # info | warning | critical
    message: str
    ts: int
    value: float | None = None
    limit_value: float | None = None

    @property
    def title(self) -> str:
        return RULE_TITLES.get(self.rule.removesuffix("_recovered"), self.rule)


class Notifier(Protocol):
    def send(self, alert: Alert, label: str) -> None: ...


class ConsoleNotifier:
    def send(self, alert: Alert, label: str) -> None:
        stamp = time.strftime("%H:%M:%S", time.localtime(alert.ts))
        marker = {"critical": "!!", "warning": "!", "info": "·"}.get(alert.severity, "·")
        print(f"[{stamp}] {marker} {label}: {alert.message}")


class TelegramNotifier:
    """Sends alerts to a Telegram chat via the bot API."""

    def __init__(self, token: str, chat_id: str, session: Any | None = None, timeout: int = 10) -> None:
        self.token = token
        self.chat_id = chat_id
        self.session = session or requests.Session()
        self.timeout = timeout

    def send(self, alert: Alert, label: str) -> None:
        icon = {"critical": "🔴", "warning": "🟡", "info": "🟢"}.get(alert.severity, "•")
        text = f"{icon} {label}\n{alert.message}"
        try:
            self.session.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text},
                timeout=self.timeout,
            )
        except Exception as exc:  # a dead notifier must not stop collection
            log.error("telegram notification failed: %s", exc)


def notifiers_from_env(env: dict[str, str] | None = None) -> list[Notifier]:
    env = dict(os.environ if env is None else env)
    result: list[Notifier] = [ConsoleNotifier()]
    token, chat_id = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        result.append(TelegramNotifier(token, chat_id))
    return result


def evaluate(reading: MeterReading, limits: Limits) -> list[Alert]:
    """Rules that can be decided from a single reading."""
    alerts: list[Alert] = []

    def add(rule: str, severity: str, message: str, value: float | None, limit: float | None) -> None:
        alerts.append(Alert(reading.device_id, rule, severity, message, reading.ts, value, limit))

    if reading.voltage is not None:
        if limits.voltage_min is not None and reading.voltage < limits.voltage_min:
            add(
                "voltage_low",
                "critical" if reading.voltage < limits.voltage_min - 15 else "warning",
                f"напряжение {reading.voltage:.1f} В ниже порога {limits.voltage_min:.0f} В",
                reading.voltage,
                limits.voltage_min,
            )
        elif limits.voltage_max is not None and reading.voltage > limits.voltage_max:
            add(
                "voltage_high",
                "critical" if reading.voltage > limits.voltage_max + 15 else "warning",
                f"напряжение {reading.voltage:.1f} В выше порога {limits.voltage_max:.0f} В",
                reading.voltage,
                limits.voltage_max,
            )

    if reading.current is not None and limits.current_max is not None and reading.current > limits.current_max:
        add(
            "current_high",
            "critical",
            f"ток {reading.current:.2f} А выше порога {limits.current_max:.0f} А",
            reading.current,
            limits.current_max,
        )

    if reading.power is not None and limits.power_max is not None and reading.power > limits.power_max:
        add(
            "power_high",
            "warning",
            f"мощность {reading.power:.0f} Вт выше порога {limits.power_max:.0f} Вт",
            reading.power,
            limits.power_max,
        )

    return alerts


class AlertEngine:
    """Evaluates rules, suppresses repeats, records and notifies."""

    def __init__(
        self,
        storage: Storage,
        panel: Panel | None = None,
        notifiers: Iterable[Notifier] | None = None,
        cooldown: int = DEFAULT_COOLDOWN,
    ) -> None:
        self.storage = storage
        self.panel = panel or Panel([])
        self.notifiers = list(notifiers) if notifiers is not None else [ConsoleNotifier()]
        self.cooldown = cooldown
        self._active: dict[tuple[str, str], int] = {}
        self._names: dict[str, str] = {}

    def label(self, device_id: str) -> str:
        if device_id not in self._names:
            rows = [d for d in self.storage.devices() if d["device_id"] == device_id]
            self._names[device_id] = rows[0]["name"] if rows else device_id
        return self.panel.label_for(device_id, self._names[device_id])

    def _emit(self, alert: Alert) -> None:
        self.storage.add_alert(alert)
        label = self.label(alert.device_id)
        for notifier in self.notifiers:
            notifier.send(alert, label)

    def check(self, reading: MeterReading) -> list[Alert]:
        """Fire new alerts for a reading and close the ones that recovered."""
        name = self._names.get(reading.device_id)
        limits = self.panel.limits_for(reading.device_id, name)
        fired = evaluate(reading, limits)
        fired_rules = {alert.rule for alert in fired}
        emitted: list[Alert] = []

        for alert in fired:
            key = (alert.device_id, alert.rule)
            last = self._active.get(key)
            if last is not None and alert.ts - last < self.cooldown:
                continue
            self._active[key] = alert.ts
            self._emit(alert)
            emitted.append(alert)

        for (device_id, rule), _ in list(self._active.items()):
            if device_id != reading.device_id or rule in fired_rules or rule.endswith("_recovered"):
                continue
            del self._active[(device_id, rule)]
            recovery = Alert(
                device_id,
                f"{rule}_recovered",
                "info",
                f"{RULE_TITLES.get(rule, rule).lower()}: норма восстановлена",
                reading.ts,
            )
            self._emit(recovery)
            emitted.append(recovery)

        return emitted

    def check_offline(self, device_ids: Iterable[str], now: int | None = None) -> list[Alert]:
        """Alert on meters that stopped reporting for longer than allowed."""
        now = now or int(time.time())
        emitted: list[Alert] = []
        for device_id in device_ids:
            limits = self.panel.limits_for(device_id, self._names.get(device_id))
            if not limits.offline_after:
                continue
            latest = self.storage.latest(device_id)
            if latest is None:
                continue
            silence = now - latest["ts"]
            key = (device_id, "offline")
            if silence <= limits.offline_after:
                if key in self._active:
                    del self._active[key]
                    recovery = Alert(device_id, "offline_recovered", "info", "связь со счётчиком восстановлена", now)
                    self._emit(recovery)
                    emitted.append(recovery)
                continue
            last = self._active.get(key)
            if last is not None and now - last < self.cooldown:
                continue
            self._active[key] = now
            alert = Alert(
                device_id,
                "offline",
                "critical",
                f"нет данных {silence // 60} мин (порог {limits.offline_after // 60} мин)",
                now,
                float(silence),
                float(limits.offline_after),
            )
            self._emit(alert)
            emitted.append(alert)
        return emitted
