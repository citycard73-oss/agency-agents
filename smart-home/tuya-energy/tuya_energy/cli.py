"""Command line interface: discover, read, log, control, report, export."""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from typing import Any

from .client import TuyaApiError, TuyaClient
from .collector import EnergyCollector
from .config import Config, ConfigError, load_dotenv
from .meters import UNITS
from .storage import Storage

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


def build(config: Config) -> tuple[EnergyCollector, Storage]:
    client = TuyaClient(config.access_id, config.access_secret, config.endpoint)
    storage = Storage(config.db_path)
    return EnergyCollector(client, storage), storage


def resolve(storage: Storage, collector: EnergyCollector, targets: list[str], uid: str | None) -> list[Any]:
    """Turn CLI device arguments into device rows, discovering if the DB is cold."""
    if not storage.devices():
        collector.discover(uid=uid)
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
    collector, storage = build(config)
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
    collector, storage = build(config)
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
        print(f"\n{row['name']}  [{row['device_id']}]")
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
    collector, storage = build(config)
    rows = resolve(storage, collector, args.device, config.uid)
    if not rows:
        return 1
    device_ids = [row["device_id"] for row in rows]
    names = {row["device_id"]: row["name"] for row in rows}
    interval = args.interval if args.interval is not None else config.interval
    print(f"Опрос {len(device_ids)} устройств каждые {interval} с. Ctrl+C — остановить. БД: {config.db_path}")

    def show(reading: Any) -> None:
        stamp = time.strftime("%H:%M:%S", time.localtime(reading.ts))
        print(f"[{stamp}] {names.get(reading.device_id, reading.device_id)}: {reading.summary()}")

    try:
        collector.watch(device_ids, interval=interval, max_cycles=args.cycles, on_reading=show)
    except KeyboardInterrupt:
        print("\nОстановлено.")
    storage.close()
    return 0


def cmd_switch(args: argparse.Namespace, config: Config) -> int:
    collector, storage = build(config)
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
    collector, storage = build(config)
    since = parse_since(args.since)
    rows = resolve(storage, collector, args.device, config.uid)
    period = args.since or "всё время"
    print(f"Отчёт за {period}\n")
    for row in rows:
        stats = storage.stats(row["device_id"], since=since)
        if not stats.get("samples"):
            print(f"{row['name']}: данных нет (запусти `watch`)")
            continue
        span_h = (stats["last_ts"] - stats["first_ts"]) / 3600 if stats["last_ts"] else 0
        print(f"{row['name']}  [{row['device_id']}]")
        print(f"  замеров        : {stats['samples']} за {span_h:.1f} ч")
        print(f"  расход         : {fmt(stats['energy_delta'], ' кВт·ч', 3)}")
        print(f"  мощность ср/макс: {fmt(stats['avg_power'], ' Вт', 1)} / {fmt(stats['max_power'], ' Вт', 1)}")
        print(f"  напряжение мин/ср/макс: {fmt(stats['min_voltage'], ' В')} / "
              f"{fmt(stats['avg_voltage'], ' В')} / {fmt(stats['max_voltage'], ' В')}")
        print(f"  ток макс       : {fmt(stats['max_current'], ' А', 3)}")
        if args.price is not None and stats["energy_delta"] is not None:
            print(f"  стоимость      : {stats['energy_delta'] * args.price:.2f}")
        print()
    storage.close()
    return 0


def cmd_export(args: argparse.Namespace, config: Config) -> int:
    _, storage = build(config)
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
    collector, storage = build(config)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuya-energy",
        description="Сбор данных и управление Wi-Fi счётчиками/реле Tuya (RELEON RV3 и совместимые).",
    )
    parser.add_argument("--db", help="путь к базе SQLite (перекрывает TUYA_DB)")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный лог")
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
    report.set_defaults(func=cmd_report)

    export = sub.add_parser("export", help="выгрузить замеры в CSV")
    export.add_argument("--out", default="readings.csv")
    export.add_argument("device", nargs="*", default=["all"])
    export.add_argument("--since", help="окно: 30m, 24h, 7d")
    export.set_defaults(func=cmd_export)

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
        print(str(exc), file=sys.stderr)
        return 2
    if args.db:
        config = Config(**{**config.__dict__, "db_path": args.db})
    try:
        return args.func(args, config)
    except TuyaApiError as exc:
        print(f"Ошибка Tuya API: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
