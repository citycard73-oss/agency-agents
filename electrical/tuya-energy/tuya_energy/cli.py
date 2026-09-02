"""Command line interface: discover, read, log, control, report, export."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
from typing import Any

from .alerts import AlertEngine, notifiers_from_env
from .client import TuyaApiError, TuyaClient
from .collector import EnergyCollector
from .config import Config, ConfigError, load_dotenv
from .dashboard import render as render_dashboard
from .local import LocalDeviceBook, LocalError, LocalClient
from .panel import ROLE_MAIN, Panel
from .storage import Storage

LOCAL_DEVICES_FILE = os.environ.get("TUYA_DEVICES_JSON", "devices.json")

log = logging.getLogger("tuya_energy.cli")

DURATION_RE = re.compile(r"^(\d+)([smhdw])$")
DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_since(value: str | None) -> int | None:
    """`24h`, `7d`, `30m` -> unix timestamp; None when not given."""
    if not value:
        return None
    match = DURATION_RE.match(value.strip().lower())
    if not match:
        raise argparse.ArgumentTypeError(f"bad duration {value!r}; use 30m, 24h, 7d")
    amount, unit = match.groups()
    return int(time.time()) - int(amount) * DURATION_UNITS[unit]


def fmt(value: Any, unit: str = "", digits: int = 2) -> str:
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}{unit}"
    return str(value)


def build(config: Config, args: argparse.Namespace | None = None) -> tuple[EnergyCollector, Storage, Panel]:
    """Wire the collector against the cloud or, with --local, against the LAN."""
    if args is not None and getattr(args, "local", False):
        book = LocalDeviceBook.load(getattr(args, "devices_json", None) or LOCAL_DEVICES_FILE)
        client: Any = LocalClient(book)
    else:
        client = TuyaClient(config.access_id, config.access_secret, config.endpoint)
    storage = Storage(config.db_path)
    panel = Panel.load(getattr(args, "panel", None) if args else None)
    return EnergyCollector(client, storage), storage, panel


def resolve(storage: Storage, collector: EnergyCollector, targets: list[str], uid: str | None) -> list[Any]:
    """Turn CLI device arguments into device rows, discovering if the DB is cold."""
    if not storage.devices():
        try:
            collector.discover(uid=uid)
        except (TuyaApiError, LocalError, OSError) as exc:
            log.warning("не удалось обновить список устройств: %s", exc)
    if not targets or targets == ["all"]:
        return storage.devices()

    resolved: list[Any] = []
    for target in targets:
        matches = storage.find_devices(target)
        if not matches:
            print(f"Устройство не найдено: {target}", file=sys.stderr)
            continue
        resolved.extend(matches)
    # de-duplicate while preserving order
    seen: set[str] = set()
    unique = []
    for row in resolved:
        if row["device_id"] not in seen:
            seen.add(row["device_id"])
            unique.append(row)
    return unique


# -- commands -------------------------------------------------------------
def cmd_devices(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    devices = collector.discover(uid=config.uid, meters_only=args.meters_only)
    if not devices:
        print("Устройств не найдено. Проверь, что аккаунт Smart Life привязан к проекту в iot.tuya.com.")
        return 1
    print(f"{'ID':24} {'ONLINE':7} {'CATEGORY':10} NAME")
    for device in devices:
        device_id = device.get("id") or device.get("device_id", "")
        online = "да" if device.get("online") else "нет"
        print(f"{device_id:24} {online:7} {str(device.get('category','')):10} {device.get('name','')}")
    storage.close()
    return 0


def cmd_status(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    rows = resolve(storage, collector, args.device, config.uid)
    if not rows:
        return 1
    for row in rows:
        try:
            reading = collector.read(row["device_id"], online=bool(row["online"]))
        except TuyaApiError as exc:
            print(f"{row['name']}: ошибка чтения — {exc}")
            continue
        if args.save:
            storage.add_reading(reading)
        print(f"\n{panel.label_for(row['device_id'], row['name'])}  [{row['device_id']}]")
        print(f"  напряжение : {fmt(reading.voltage, ' В')}")
        print(f"  ток        : {fmt(reading.current, ' А', 3)}")
        print(f"  мощность   : {fmt(reading.power, ' Вт', 1)}")
        print(f"  энергия    : {fmt(reading.energy_total, ' кВт·ч', 3)}")
        if reading.frequency is not None:
            print(f"  частота    : {fmt(reading.frequency, ' Гц')}")
        if reading.temperature is not None:
            print(f"  температура: {fmt(reading.temperature, ' °C', 1)}")
        print(f"  реле       : {'ВКЛ' if reading.switch else 'ВЫКЛ' if reading.switch is not None else '—'}")
        if args.raw:
            for code, value in sorted(reading.raw.items()):
                print(f"    {code:24} {value}")
    storage.close()
    return 0


def cmd_watch(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    rows = resolve(storage, collector, args.device, config.uid)
    if not rows:
        return 1
    device_ids = [row["device_id"] for row in rows]
    names = {row["device_id"]: panel.label_for(row["device_id"], row["name"]) for row in rows}
    interval = args.interval if args.interval is not None else config.interval
    engine = None
    if not args.no_alerts:
        engine = AlertEngine(storage, panel, notifiers_from_env())
        print(f"Алерты включены (правил по коридору напряжения и току — из {len(panel) or 'умолчаний'})")
    print(f"Опрос {len(device_ids)} устройств каждые {interval} с. Ctrl+C — остановить. БД: {config.db_path}")

    def show(reading: Any) -> None:
        stamp = time.strftime("%H:%M:%S", time.localtime(reading.ts))
        print(f"[{stamp}] {names.get(reading.device_id, reading.device_id)}: {reading.summary()}")
        if engine:
            engine.check(reading)

    try:
        collector.watch(device_ids, interval=interval, max_cycles=args.cycles, on_reading=show)
    except KeyboardInterrupt:
        print("\nОстановлено.")
    storage.close()
    return 0


def cmd_switch(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    rows = resolve(storage, collector, args.device, config.uid)
    if not rows:
        return 1
    if len(rows) > 1 and not args.yes:
        names = ", ".join(row["name"] for row in rows)
        print(f"Под условие подходит {len(rows)} устройств ({names}). Повтори с --yes или уточни имя.")
        return 2
    state = args.state == "on"
    exit_code = 0
    for row in rows:
        try:
            collector.set_switch(row["device_id"], state)
            print(f"{row['name']}: {'ВКЛЮЧЕНО' if state else 'ВЫКЛЮЧЕНО'}")
        except TuyaApiError as exc:
            print(f"{row['name']}: не удалось переключить — {exc}", file=sys.stderr)
            exit_code = 1
    storage.close()
    return exit_code


def cmd_report(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    since = parse_since(args.since)
    rows = resolve(storage, collector, args.device, config.uid)
    period = args.since or "всё время"
    print(f"Отчёт за {period}\n")
    per_device: dict[str, float] = {}
    for row in rows:
        stats = storage.stats(row["device_id"], since=since)
        if not stats.get("samples"):
            print(f"{row['name']}: данных нет (запусти `watch`)")
            continue
        if panel.counts_toward_total(row["device_id"], row["name"]) and stats.get("energy_delta"):
            per_device[row["device_id"]] = stats["energy_delta"]
        span_h = (stats["last_ts"] - stats["first_ts"]) / 3600 if stats["last_ts"] else 0
        print(f"{panel.label_for(row['device_id'], row['name'])}  [{row['device_id']}]")
        print(f"  замеров        : {stats['samples']} за {span_h:.1f} ч")
        print(f"  расход         : {fmt(stats['energy_delta'], ' кВт·ч', 3)}")
        print(f"  мощность ср/макс: {fmt(stats['avg_power'], ' Вт', 1)} / {fmt(stats['max_power'], ' Вт', 1)}")
        print(f"  напряжение мин/ср/макс: {fmt(stats['min_voltage'], ' В')} / "
              f"{fmt(stats['avg_voltage'], ' В')} / {fmt(stats['max_voltage'], ' В')}")
        print(f"  ток макс       : {fmt(stats['max_current'], ' А', 3)}")
        if args.price is not None and stats["energy_delta"] is not None:
            print(f"  стоимость      : {stats['energy_delta'] * args.price:.2f}")
        print()

    print_total(storage, panel, rows, per_device, since, args.price)
    storage.close()
    return 0


def print_total(
    storage: Storage,
    panel: Panel,
    rows: list[Any],
    per_device: dict[str, float],
    since: int | None,
    price: float | None,
) -> None:
    """Whole-house total: outgoing lines summed, the main meter kept apart."""
    if len(per_device) < 2:
        return
    names = {row["device_id"]: row["name"] for row in rows}
    total = sum(per_device.values())
    print("ИТОГО ПО ДОМУ")
    print(f"  расход по {len(per_device)} линиям: {total:.3f} кВт·ч")
    if price is not None:
        print(f"  стоимость              : {total * price:.2f}")

    by_phase: dict[str, float] = {}
    for device_id, value in per_device.items():
        phase = panel.phase_for(device_id, names.get(device_id)) or "без фазы"
        by_phase[phase] = by_phase.get(phase, 0.0) + value
    if len(by_phase) > 1:
        parts = "  ".join(f"{phase} {value:.3f}" for phase, value in sorted(by_phase.items()))
        print(f"  по фазам, кВт·ч        : {parts}")
        values = list(by_phase.values())
        if max(values) > 0:
            print(f"  перекос фаз            : {(max(values) - min(values)) / max(values) * 100:.0f}%")

    for row in rows:
        if panel.role_for(row["device_id"], row["name"]) != ROLE_MAIN:
            continue
        main_energy = storage.stats(row["device_id"], since=since).get("energy_delta")
        if main_energy is None:
            continue
        print(
            f"  по вводу «{panel.label_for(row['device_id'], row['name'])}»: {main_energy:.3f} кВт·ч "
            f"(расхождение {main_energy - total:+.3f} — нагрузки мимо этих линий)"
        )
    print()


def cmd_export(args: argparse.Namespace, config: Config) -> int:
    _, storage, panel = build(config, args)
    since = parse_since(args.since)
    device_id = None
    if args.device and args.device != ["all"]:
        matches = storage.find_devices(args.device[0])
        if not matches:
            print(f"Устройство не найдено: {args.device[0]}", file=sys.stderr)
            return 1
        device_id = matches[0]["device_id"]
    count = storage.export_csv(args.out, device_id=device_id, since=since)
    print(f"Выгружено {count} строк в {args.out}")
    storage.close()
    return 0


def cmd_protection(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    rows = resolve(storage, collector, args.device, config.uid)
    for row in rows:
        settings = collector.protection(row["device_id"])
        print(f"\n{row['name']}  [{row['device_id']}]")
        if not settings:
            print("  уставки защиты не публикуются этой прошивкой")
        for code, value in sorted(settings.items()):
            print(f"  {code:24} {value}")
    storage.close()
    return 0


def cmd_alerts(args: argparse.Namespace, config: Config) -> int:
    collector, storage, panel = build(config, args)
    since = parse_since(args.since)
    rows = resolve(storage, collector, args.device, config.uid)
    names = {row["device_id"]: row["name"] for row in rows}

    if args.check:
        engine = AlertEngine(storage, panel, notifiers_from_env())
        device_ids = [row["device_id"] for row in rows]
        fired = []
        for reading in collector.poll_once(device_ids):
            fired.extend(engine.check(reading))
        fired.extend(engine.check_offline(device_ids))
        if not fired:
            print("Всё в норме.")
        storage.close()
        return 0

    device_id = rows[0]["device_id"] if len(rows) == 1 else None
    history = storage.alerts(device_id=device_id, since=since, limit=args.limit)
    if not history:
        print("Событий нет.")
        storage.close()
        return 0
    for row in history:
        stamp = time.strftime("%d.%m %H:%M", time.localtime(row["ts"]))
        marker = {"critical": "!!", "warning": "!", "info": "·"}.get(row["severity"], "·")
        label = panel.label_for(row["device_id"], names.get(row["device_id"]))
        print(f"{stamp} {marker} {label}: {row['message']}")
    storage.close()
    return 0


def cmd_dashboard(args: argparse.Namespace, config: Config) -> int:
    _, storage, panel = build(config, args)
    since = parse_since(args.since)
    html = render_dashboard(storage, panel, since=since, period_label=args.since or "всё время")
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(html)
    print(f"Дашборд собран: {args.out} ({len(html) // 1024} КБ) — открой в браузере")
    storage.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuya-energy",
        description="Сбор данных и управление Wi-Fi счётчиками/реле Tuya (RELEON RV3 и совместимые).",
    )
    parser.add_argument("--db", help="путь к базе SQLite (перекрывает TUYA_DB)")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный лог")
    parser.add_argument("--panel", help="карта щита (по умолчанию panel.toml рядом или в electrical/)")
    parser.add_argument("--local", action="store_true", help="опрашивать по локальной сети через tinytuya, без облака")
    parser.add_argument("--devices-json", help="файл devices.json от `tinytuya wizard` для --local")
    sub = parser.add_subparsers(dest="command", required=True)

    devices = sub.add_parser("devices", help="найти устройства в облаке Tuya")
    devices.add_argument("--meters-only", action="store_true", help="только счётчики/реле учёта")
    devices.set_defaults(func=cmd_devices)

    status = sub.add_parser("status", help="текущие показания")
    status.add_argument("device", nargs="*", default=["all"], help="имя (подстрока) или device_id")
    status.add_argument("--raw", action="store_true", help="показать все датапоинты")
    status.add_argument("--save", action="store_true", help="записать замер в базу")
    status.set_defaults(func=cmd_status)

    watch = sub.add_parser("watch", help="периодический опрос с записью в базу")
    watch.add_argument("device", nargs="*", default=["all"])
    watch.add_argument("--interval", type=int, help="секунд между опросами")
    watch.add_argument("--cycles", type=int, help="остановиться после N циклов")
    watch.add_argument("--no-alerts", action="store_true", help="не проверять пороги во время опроса")
    watch.set_defaults(func=cmd_watch)

    switch = sub.add_parser("switch", help="включить/выключить реле")
    switch.add_argument("state", choices=["on", "off"])
    switch.add_argument("device", nargs="+")
    switch.add_argument("--yes", action="store_true", help="подтвердить переключение нескольких устройств")
    switch.set_defaults(func=cmd_switch)

    report = sub.add_parser("report", help="сводка потребления из базы")
    report.add_argument("device", nargs="*", default=["all"])
    report.add_argument("--since", help="окно: 30m, 24h, 7d")
    report.add_argument("--price", type=float, help="цена за кВт·ч для расчёта стоимости")
    report.set_defaults(func=cmd_report, needs_cloud=False)

    export = sub.add_parser("export", help="выгрузить замеры в CSV")
    export.add_argument("--out", default="readings.csv")
    export.add_argument("device", nargs="*", default=["all"])
    export.add_argument("--since", help="окно: 30m, 24h, 7d")
    export.set_defaults(func=cmd_export, needs_cloud=False)

    alerts = sub.add_parser("alerts", help="события: история или разовая проверка порогов")
    alerts.add_argument("device", nargs="*", default=["all"])
    alerts.add_argument("--check", action="store_true", help="опросить сейчас и проверить пороги")
    alerts.add_argument("--since", help="окно истории: 24h, 7d")
    alerts.add_argument("--limit", type=int, default=50)
    alerts.set_defaults(func=cmd_alerts, needs_cloud=False)

    dashboard = sub.add_parser("dashboard", help="собрать HTML-дашборд из накопленных данных")
    dashboard.add_argument("--out", default="dashboard.html")
    dashboard.add_argument("--since", help="окно: 24h, 7d, 30d")
    dashboard.set_defaults(func=cmd_dashboard, needs_cloud=False)

    protection = sub.add_parser("protection", help="уставки защиты по напряжению/току")
    protection.add_argument("device", nargs="*", default=["all"])
    protection.set_defaults(func=cmd_protection)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    load_dotenv()
    try:
        config = Config.from_env()
    except ConfigError as exc:
        offline_ok = args.local or not getattr(args, "needs_cloud", True)
        if not offline_ok:
            print(str(exc), file=sys.stderr)
            return 2
        # Local polling and report-only commands need no cloud credentials.
        config = Config.from_env({**os.environ, "TUYA_ACCESS_ID": "local", "TUYA_ACCESS_SECRET": "local"})
    if args.db:
        config = Config(**{**config.__dict__, "db_path": args.db})
    try:
        return args.func(args, config)
    except TuyaApiError as exc:
        print(f"Ошибка Tuya API: {exc}", file=sys.stderr)
        return 1
    except LocalError as exc:
        print(f"Локальный опрос недоступен: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
