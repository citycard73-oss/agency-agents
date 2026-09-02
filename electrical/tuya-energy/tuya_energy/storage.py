"""SQLite storage for device inventory and meter readings."""

from __future__ import annotations

import csv
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable, Sequence

from .meters import MeterReading

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    device_id    TEXT PRIMARY KEY,
    name         TEXT,
    category     TEXT,
    product_name TEXT,
    ip           TEXT,
    online       INTEGER,
    updated_at   INTEGER
);

CREATE TABLE IF NOT EXISTS readings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id    TEXT NOT NULL,
    ts           INTEGER NOT NULL,
    voltage      REAL,
    current      REAL,
    power        REAL,
    energy_total REAL,
    frequency    REAL,
    power_factor REAL,
    temperature  REAL,
    switch       INTEGER,
    online       INTEGER,
    raw          TEXT
);

CREATE INDEX IF NOT EXISTS readings_device_ts ON readings (device_id, ts);
CREATE UNIQUE INDEX IF NOT EXISTS readings_unique ON readings (device_id, ts);

CREATE TABLE IF NOT EXISTS alerts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    ts        INTEGER NOT NULL,
    rule      TEXT NOT NULL,
    severity  TEXT NOT NULL,
    message   TEXT NOT NULL,
    value     REAL,
    limit_value REAL
);

CREATE INDEX IF NOT EXISTS alerts_device_ts ON alerts (device_id, ts);
"""

READING_COLUMNS = (
    "voltage",
    "current",
    "power",
    "energy_total",
    "frequency",
    "power_factor",
    "temperature",
)


class Storage:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- devices ----------------------------------------------------------
    def upsert_devices(self, devices: Iterable[dict[str, Any]]) -> int:
        rows = [
            (
                d.get("id") or d.get("device_id"),
                d.get("name"),
                d.get("category"),
                d.get("product_name"),
                d.get("ip"),
                int(bool(d.get("online"))),
                int(time.time()),
            )
            for d in devices
        ]
        rows = [r for r in rows if r[0]]
        with self.conn:
            self.conn.executemany(
                """INSERT INTO devices (device_id, name, category, product_name, ip, online, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET
                       name=excluded.name, category=excluded.category,
                       product_name=excluded.product_name, ip=excluded.ip,
                       online=excluded.online, updated_at=excluded.updated_at""",
                rows,
            )
        return len(rows)

    def devices(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM devices ORDER BY name"))

    def find_devices(self, needle: str) -> list[sqlite3.Row]:
        """Resolve a device by exact id or case-insensitive name substring."""
        exact = list(self.conn.execute("SELECT * FROM devices WHERE device_id = ?", (needle,)))
        if exact:
            return exact
        like = f"%{needle.lower()}%"
        return list(
            self.conn.execute(
                "SELECT * FROM devices WHERE lower(name) LIKE ? ORDER BY name", (like,)
            )
        )

    # -- readings ---------------------------------------------------------
    def add_reading(self, reading: MeterReading) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT OR REPLACE INTO readings
                   (device_id, ts, voltage, current, power, energy_total, frequency,
                    power_factor, temperature, switch, online, raw)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    reading.device_id,
                    reading.ts,
                    reading.voltage,
                    reading.current,
                    reading.power,
                    reading.energy_total,
                    reading.frequency,
                    reading.power_factor,
                    reading.temperature,
                    None if reading.switch is None else int(reading.switch),
                    None if reading.online is None else int(reading.online),
                    json.dumps(reading.raw, ensure_ascii=False),
                ),
            )

    def readings(self, device_id: str | None = None, since: int | None = None) -> list[sqlite3.Row]:
        query = "SELECT * FROM readings WHERE 1=1"
        params: list[Any] = []
        if device_id:
            query += " AND device_id = ?"
            params.append(device_id)
        if since:
            query += " AND ts >= ?"
            params.append(since)
        query += " ORDER BY ts"
        return list(self.conn.execute(query, params))

    def stats(self, device_id: str, since: int | None = None) -> dict[str, Any]:
        """Aggregate a window: energy delta, power envelope, voltage envelope."""
        params: list[Any] = [device_id]
        window = ""
        if since:
            window = " AND ts >= ?"
            params.append(since)

        row = self.conn.execute(
            f"""SELECT COUNT(*) AS samples,
                       MIN(ts) AS first_ts, MAX(ts) AS last_ts,
                       AVG(power) AS avg_power, MAX(power) AS max_power,
                       MIN(voltage) AS min_voltage, MAX(voltage) AS max_voltage,
                       AVG(voltage) AS avg_voltage, MAX(current) AS max_current,
                       MIN(energy_total) AS energy_start, MAX(energy_total) AS energy_end
                FROM readings WHERE device_id = ?{window}""",
            params,
        ).fetchone()

        stats = dict(row) if row else {}
        start, end = stats.get("energy_start"), stats.get("energy_end")
        stats["energy_delta"] = round(end - start, 3) if start is not None and end is not None else None
        return stats

    def latest(self, device_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM readings WHERE device_id = ? ORDER BY ts DESC LIMIT 1", (device_id,)
        ).fetchone()

    # -- export -----------------------------------------------------------
    def export_csv(self, out_path: str | Path, device_id: str | None = None, since: int | None = None) -> int:
        rows = self.readings(device_id=device_id, since=since)
        names = {d["device_id"]: d["name"] for d in self.devices()}
        header = ["ts", "datetime", "device_id", "device_name", *READING_COLUMNS, "switch", "online"]
        with closing(open(out_path, "w", newline="", encoding="utf-8")) as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            for row in rows:
                writer.writerow(
                    [
                        row["ts"],
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"])),
                        row["device_id"],
                        names.get(row["device_id"], ""),
                        *[row[c] for c in READING_COLUMNS],
                        row["switch"],
                        row["online"],
                    ]
                )
        return len(rows)

    # -- alerts -----------------------------------------------------------
    def add_alert(self, alert: Any) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO alerts (device_id, ts, rule, severity, message, value, limit_value)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    alert.device_id,
                    alert.ts,
                    alert.rule,
                    alert.severity,
                    alert.message,
                    alert.value,
                    alert.limit_value,
                ),
            )

    def alerts(
        self,
        device_id: str | None = None,
        since: int | None = None,
        limit: int = 200,
    ) -> list[sqlite3.Row]:
        query = "SELECT * FROM alerts WHERE 1=1"
        params: list[Any] = []
        if device_id:
            query += " AND device_id = ?"
            params.append(device_id)
        if since:
            query += " AND ts >= ?"
            params.append(since)
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        return list(self.conn.execute(query, params))

    def last_alert(self, device_id: str, rule: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM alerts WHERE device_id = ? AND rule = ? ORDER BY ts DESC LIMIT 1",
            (device_id, rule),
        ).fetchone()

    def daily_energy(self, device_id: str, since: int | None = None) -> list[tuple[str, float]]:
        """Per-day consumption: last minus first energy counter of each day."""
        params: list[Any] = [device_id]
        window = ""
        if since:
            window = " AND ts >= ?"
            params.append(since)
        rows = self.conn.execute(
            f"""SELECT date(ts, 'unixepoch', 'localtime') AS day,
                       MIN(energy_total) AS lo, MAX(energy_total) AS hi
                FROM readings
                WHERE device_id = ? AND energy_total IS NOT NULL{window}
                GROUP BY day ORDER BY day""",
            params,
        ).fetchall()
        return [(row["day"], round(row["hi"] - row["lo"], 3)) for row in rows]

    # -- aggregation across lines -----------------------------------------
    def power_series(
        self, device_id: str, since: int | None = None, bucket: int = 300
    ) -> list[tuple[int, float]]:
        """Average power per time bucket — one line of a multi-series chart."""
        params: list[Any] = [bucket, bucket, device_id]
        window = ""
        if since:
            window = " AND ts >= ?"
            params.append(since)
        rows = self.conn.execute(
            f"""SELECT (ts / ?) * ? AS bucket, AVG(power) AS power
                FROM readings
                WHERE power IS NOT NULL AND device_id = ?{window}
                GROUP BY bucket ORDER BY bucket""",
            params,
        ).fetchall()
        return [(int(row["bucket"]), round(row["power"], 1)) for row in rows]

    def combined_power(
        self, device_ids: Sequence[str], since: int | None = None, bucket: int = 300
    ) -> list[tuple[int, float]]:
        """Total load of several meters: per-device average per bucket, then summed.

        Bucketing is what makes the sum honest — readings from different meters
        land seconds apart, so adding raw rows by timestamp would miss most of them.
        """
        if not device_ids:
            return []
        placeholders = ",".join("?" for _ in device_ids)
        params: list[Any] = [bucket, bucket, *device_ids]
        window = ""
        if since:
            window = " AND ts >= ?"
            params.append(since)
        rows = self.conn.execute(
            f"""SELECT bucket, SUM(power) AS total FROM (
                    SELECT device_id, (ts / ?) * ? AS bucket, AVG(power) AS power
                    FROM readings
                    WHERE power IS NOT NULL AND device_id IN ({placeholders}){window}
                    GROUP BY device_id, bucket
                ) GROUP BY bucket ORDER BY bucket""",
            params,
        ).fetchall()
        return [(int(row["bucket"]), round(row["total"], 1)) for row in rows]

    def combined_daily_energy(
        self, device_ids: Sequence[str], since: int | None = None
    ) -> list[tuple[str, float]]:
        """Per-day consumption of several meters added together."""
        totals: dict[str, float] = {}
        for device_id in device_ids:
            for day, value in self.daily_energy(device_id, since=since):
                totals[day] = round(totals.get(day, 0.0) + value, 3)
        return sorted(totals.items())
