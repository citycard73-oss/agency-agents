"""Offline tests: signing, datapoint decoding, storage aggregation, CLI wiring."""

from __future__ import annotations

import base64
import hashlib
import hmac
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tuya_energy.client import canonical_path, sign, string_to_sign  # noqa: E402
from tuya_energy.collector import EnergyCollector  # noqa: E402
from tuya_energy.config import Config, ConfigError  # noqa: E402
from tuya_energy.meters import (  # noqa: E402
    decode_phase,
    is_energy_meter,
    normalize,
    parse_specification,
    protection_settings,
)
from tuya_energy.storage import Storage  # noqa: E402


class FakeClient:
    """Stands in for TuyaClient; records the commands it was asked to send."""

    def __init__(self, status, spec=None, devices=None):
        self._status = status
        self._spec = spec or {}
        self._devices = devices or []
        self.sent = []

    def list_devices(self, uid=None, page_size=100):
        return self._devices

    def status(self, device_id):
        return self._status

    def specification(self, device_id):
        return self._spec

    def send_commands(self, device_id, commands):
        self.sent.append((device_id, commands))
        return True


class SigningTests(unittest.TestCase):
    def test_canonical_path_sorts_and_skips_none(self):
        self.assertEqual(canonical_path("/v1.0/x", None), "/v1.0/x")
        self.assertEqual(
            canonical_path("/v1.0/x", {"b": 2, "a": 1, "c": None}), "/v1.0/x?a=1&b=2"
        )

    def test_string_to_sign_uses_empty_body_hash(self):
        empty = hashlib.sha256(b"").hexdigest()
        self.assertEqual(
            string_to_sign("get", "/v1.0/token?grant_type=1", ""),
            f"GET\n{empty}\n\n/v1.0/token?grant_type=1",
        )

    def test_string_to_sign_hashes_body(self):
        body = '{"commands":[]}'
        expected = hashlib.sha256(body.encode()).hexdigest()
        self.assertIn(expected, string_to_sign("POST", "/p", body))

    def test_sign_is_uppercase_hmac_sha256(self):
        expected = hmac.new(b"secret", b"message", hashlib.sha256).hexdigest().upper()
        self.assertEqual(sign("secret", "message"), expected)


class DatapointTests(unittest.TestCase):
    def test_parse_specification_converts_scale_to_multiplier(self):
        spec = {
            "status": [
                {"code": "cur_voltage", "values": '{"unit":"V","scale":1}'},
                {"code": "cur_current", "values": '{"unit":"mA","scale":3}'},
                {"code": "switch", "values": "{}"},
            ]
        }
        scales = parse_specification(spec)
        self.assertAlmostEqual(scales["cur_voltage"], 0.1)
        self.assertAlmostEqual(scales["cur_current"], 0.001)
        self.assertNotIn("switch", scales)

    def test_normalize_applies_spec_scales(self):
        status = [
            {"code": "cur_voltage", "value": 2312},
            {"code": "cur_current", "value": 4500},
            {"code": "cur_power", "value": 10250},
            {"code": "add_ele", "value": 1234},
            {"code": "switch", "value": True},
        ]
        scales = {"cur_voltage": 0.1, "cur_current": 0.001, "cur_power": 0.1, "add_ele": 0.01}
        reading = normalize("dev1", status, scales=scales, ts=1000)
        self.assertAlmostEqual(reading.voltage, 231.2)
        self.assertAlmostEqual(reading.current, 4.5)
        self.assertAlmostEqual(reading.power, 1025.0)
        self.assertAlmostEqual(reading.energy_total, 12.34)
        self.assertTrue(reading.switch)
        self.assertEqual(reading.ts, 1000)
        self.assertEqual(reading.raw["cur_voltage"], 2312)

    def test_normalize_falls_back_when_spec_missing(self):
        reading = normalize("dev1", [{"code": "cur_voltage", "value": 2295}])
        self.assertAlmostEqual(reading.voltage, 229.5)

    def test_normalize_decodes_phase_blob(self):
        blob = base64.b64encode(
            (2301).to_bytes(2, "big") + (4520).to_bytes(3, "big") + (1039).to_bytes(3, "big")
        ).decode()
        reading = normalize("dev1", [{"code": "phase_a", "value": blob}])
        self.assertAlmostEqual(reading.voltage, 230.1)
        self.assertAlmostEqual(reading.current, 4.52)
        self.assertAlmostEqual(reading.power, 1039.0)

    def test_decode_phase_rejects_garbage(self):
        self.assertEqual(decode_phase("not-base64!!"), {})
        self.assertEqual(decode_phase(base64.b64encode(b"123").decode()), {})

    def test_summary_is_human_readable(self):
        reading = normalize("dev1", [{"code": "cur_voltage", "value": 2300}, {"code": "switch", "value": False}])
        self.assertIn("230.00V", reading.summary())
        self.assertIn("OFF", reading.summary())

    def test_protection_settings_extracted(self):
        status = [
            {"code": "over_voltage_set", "value": 275},
            {"code": "under_voltage_set", "value": 170},
            {"code": "cur_voltage", "value": 2300},
        ]
        self.assertEqual(
            protection_settings(status), {"over_voltage_set": 275, "under_voltage_set": 170}
        )

    def test_is_energy_meter_detects_by_datapoints_and_category(self):
        self.assertTrue(is_energy_meter({"category": "zndb"}))
        self.assertTrue(is_energy_meter({"category": "xx"}, [{"code": "cur_power"}]))
        self.assertTrue(is_energy_meter({"category": "xx"}, [{"code": "phase_a"}]))
        self.assertFalse(is_energy_meter({"category": "dj"}, [{"code": "bright_value"}]))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def _reading(self, ts, energy, power, voltage=230.0):
        return normalize(
            "dev1",
            [
                {"code": "cur_voltage", "value": int(voltage * 10)},
                {"code": "cur_power", "value": int(power * 10)},
                {"code": "add_ele", "value": int(energy * 100)},
            ],
            ts=ts,
        )

    def test_upsert_devices_is_idempotent(self):
        device = {"id": "dev1", "name": "Счётчик 1", "category": "zndb", "online": True}
        self.storage.upsert_devices([device])
        self.storage.upsert_devices([{**device, "name": "Счётчик 1 (кухня)", "online": False}])
        rows = self.storage.devices()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Счётчик 1 (кухня)")
        self.assertEqual(rows[0]["online"], 0)

    def test_find_devices_by_id_and_name(self):
        self.storage.upsert_devices([{"id": "dev1", "name": "Умный счетчик RV3 2"}])
        self.assertEqual(len(self.storage.find_devices("dev1")), 1)
        self.assertEqual(len(self.storage.find_devices("rv3")), 1)
        self.assertEqual(self.storage.find_devices("нет такого"), [])

    def test_stats_computes_energy_delta_and_envelope(self):
        base = int(time.time()) - 3600
        for index, (energy, power, voltage) in enumerate(
            [(100.0, 500.0, 228.0), (100.5, 900.0, 231.0), (101.25, 700.0, 235.0)]
        ):
            self.storage.add_reading(self._reading(base + index * 60, energy, power, voltage))
        stats = self.storage.stats("dev1")
        self.assertEqual(stats["samples"], 3)
        self.assertAlmostEqual(stats["energy_delta"], 1.25, places=2)
        self.assertAlmostEqual(stats["max_power"], 900.0, places=1)
        self.assertAlmostEqual(stats["min_voltage"], 228.0, places=1)
        self.assertAlmostEqual(stats["max_voltage"], 235.0, places=1)

    def test_readings_respect_since_window(self):
        now = int(time.time())
        self.storage.add_reading(self._reading(now - 7200, 10.0, 100.0))
        self.storage.add_reading(self._reading(now - 60, 11.0, 200.0))
        self.assertEqual(len(self.storage.readings("dev1", since=now - 3600)), 1)

    def test_duplicate_timestamp_replaces_instead_of_duplicating(self):
        self.storage.add_reading(self._reading(1700, 10.0, 100.0))
        self.storage.add_reading(self._reading(1700, 10.0, 150.0))
        rows = self.storage.readings("dev1")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["power"], 150.0, places=1)

    def test_export_csv_writes_header_and_rows(self):
        self.storage.upsert_devices([{"id": "dev1", "name": "Счётчик"}])
        self.storage.add_reading(self._reading(1700, 10.0, 100.0))
        out = Path(self.tmp.name) / "out.csv"
        self.assertEqual(self.storage.export_csv(out), 1)
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertIn("device_name", lines[0])
        self.assertIn("Счётчик", lines[1])


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "test.db")
        self.client = FakeClient(
            status=[
                {"code": "cur_voltage", "value": 2305},
                {"code": "cur_power", "value": 8000},
                {"code": "add_ele", "value": 5000},
                {"code": "switch", "value": True},
            ],
            spec={
                "status": [{"code": "cur_voltage", "values": '{"scale":1}'}],
                "functions": [{"code": "switch", "values": "{}"}],
            },
            devices=[{"id": "dev1", "name": "RV3", "category": "zndb", "online": True}],
        )
        self.collector = EnergyCollector(self.client, self.storage)

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def test_discover_filters_meters_and_persists(self):
        devices = self.collector.discover(meters_only=True)
        self.assertEqual(len(devices), 1)
        self.assertEqual(self.storage.devices()[0]["name"], "RV3")

    def test_poll_once_persists_readings(self):
        self.collector.poll_once(["dev1"])
        latest = self.storage.latest("dev1")
        self.assertAlmostEqual(latest["voltage"], 230.5, places=1)
        self.assertEqual(latest["switch"], 1)

    def test_watch_stops_after_max_cycles(self):
        cycles = self.collector.watch(["dev1"], interval=0, max_cycles=3)
        self.assertEqual(cycles, 3)

    def test_set_switch_uses_writable_datapoint(self):
        self.assertTrue(self.collector.set_switch("dev1", False))
        self.assertEqual(self.client.sent[-1], ("dev1", [{"code": "switch", "value": False}]))

    def test_specification_is_cached(self):
        calls = []
        original = self.client.specification
        self.client.specification = lambda device_id: (calls.append(device_id), original(device_id))[1]
        self.collector.read("dev1")
        self.collector.read("dev1")
        self.assertEqual(len(calls), 1)


class ConfigTests(unittest.TestCase):
    def test_missing_credentials_raise(self):
        with self.assertRaises(ConfigError):
            Config.from_env({})

    def test_region_maps_to_endpoint(self):
        config = Config.from_env({"TUYA_ACCESS_ID": "a", "TUYA_ACCESS_SECRET": "b", "TUYA_REGION": "eu"})
        self.assertEqual(config.endpoint, "https://openapi.tuyaeu.com")

    def test_unknown_region_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env({"TUYA_ACCESS_ID": "a", "TUYA_ACCESS_SECRET": "b", "TUYA_REGION": "mars"})

    def test_too_fast_interval_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env({"TUYA_ACCESS_ID": "a", "TUYA_ACCESS_SECRET": "b", "TUYA_INTERVAL": "1"})


class CliHelperTests(unittest.TestCase):
    def test_parse_since_supports_common_units(self):
        from tuya_energy.cli import parse_since

        now = int(time.time())
        self.assertIsNone(parse_since(None))
        self.assertAlmostEqual(parse_since("30m"), now - 1800, delta=2)
        self.assertAlmostEqual(parse_since("24h"), now - 86400, delta=2)
        self.assertAlmostEqual(parse_since("7d"), now - 604800, delta=2)

    def test_parse_since_rejects_garbage(self):
        import argparse

        from tuya_energy.cli import parse_since

        with self.assertRaises(argparse.ArgumentTypeError):
            parse_since("вчера")

    def test_fmt_handles_none(self):
        from tuya_energy.cli import fmt

        self.assertEqual(fmt(None), "—")
        self.assertEqual(fmt(230.456, " В"), "230.46 В")


if __name__ == "__main__":
    unittest.main(verbosity=2)
