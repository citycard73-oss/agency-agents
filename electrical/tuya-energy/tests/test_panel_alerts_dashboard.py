"""Offline tests for the panel map, alert rules, dashboard and local polling."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tuya_energy.alerts import Alert, AlertEngine, TelegramNotifier, evaluate, notifiers_from_env  # noqa: E402
from tuya_energy.dashboard import bar_chart, line_chart, render  # noqa: E402
from tuya_energy.local import LocalClient, LocalDeviceBook, LocalError  # noqa: E402
from tuya_energy.meters import normalize  # noqa: E402
from tuya_energy.panel import Limits, Panel  # noqa: E402
from tuya_energy.storage import Storage  # noqa: E402

PANEL_TOML = """
[defaults.limits]
voltage_min = 198
voltage_max = 253
offline_after = 600

[[device]]
match = "RV3 на DIN-рейку 2"
room = "Кухня"
line = "розетки"
breaker = "C16"
[device.limits]
current_max = 16

[[device]]
id = "dev_house"
room = "Ввод"
line = "дом"
"""


def reading(device_id="dev1", voltage=230.0, current=1.0, power=230.0, energy=10.0, ts=1000):
    return normalize(
        device_id,
        [
            {"code": "cur_voltage", "value": int(voltage * 10)},
            {"code": "cur_current", "value": int(current * 1000)},
            {"code": "cur_power", "value": int(power * 10)},
            {"code": "add_ele", "value": int(energy * 100)},
        ],
        ts=ts,
    )


class PanelTests(unittest.TestCase):
    def setUp(self):
        import tomllib

        self.panel = Panel.parse(tomllib.loads(PANEL_TOML))

    def test_entry_matches_by_name_substring(self):
        self.assertEqual(self.panel.label_for("x", "Умный счетчик RV3 на DIN-рейку 2"), "Кухня · розетки")

    def test_entry_matches_by_device_id_first(self):
        self.assertEqual(self.panel.label_for("dev_house", "что угодно"), "Ввод · дом")

    def test_unknown_device_falls_back_to_app_name(self):
        self.assertEqual(self.panel.label_for("zzz", "Лампа"), "Лампа")

    def test_limits_inherit_defaults_and_override(self):
        limits = self.panel.limits_for("x", "RV3 на DIN-рейку 2")
        self.assertEqual(limits.voltage_min, 198)
        self.assertEqual(limits.current_max, 16)
        self.assertIsNone(self.panel.limits_for("zzz").current_max)

    def test_missing_file_yields_empty_panel(self):
        panel = Panel.load("/nonexistent/panel.toml")
        self.assertEqual(len(panel), 0)
        self.assertEqual(panel.limits_for("x").voltage_max, 253.0)

    def test_load_reads_toml_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel.toml"
            path.write_text(PANEL_TOML, encoding="utf-8")
            panel = Panel.load(path)
        self.assertEqual(len(panel), 2)


class AlertRuleTests(unittest.TestCase):
    limits = Limits(voltage_min=198, voltage_max=253, current_max=16, power_max=4000)

    def test_low_voltage_fires(self):
        alerts = evaluate(reading(voltage=185.0), self.limits)
        self.assertEqual([a.rule for a in alerts], ["voltage_low"])
        self.assertEqual(alerts[0].severity, "warning")

    def test_deep_sag_is_critical(self):
        self.assertEqual(evaluate(reading(voltage=150.0), self.limits)[0].severity, "critical")

    def test_high_voltage_fires(self):
        self.assertEqual([a.rule for a in evaluate(reading(voltage=290.0), self.limits)], ["voltage_high"])

    def test_normal_voltage_is_silent(self):
        self.assertEqual(evaluate(reading(voltage=231.0), self.limits), [])

    def test_overcurrent_and_overpower(self):
        rules = {a.rule for a in evaluate(reading(current=20.0, power=5000.0), self.limits)}
        self.assertEqual(rules, {"current_high", "power_high"})

    def test_missing_limits_disable_rules(self):
        self.assertEqual(evaluate(reading(current=99.0), Limits(voltage_min=None, voltage_max=None)), [])


class AlertEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "a.db")
        self.storage.upsert_devices([{"id": "dev1", "name": "RV3 на DIN-рейку 2"}])
        self.sent: list[tuple[Alert, str]] = []

        class Recorder:
            def send(inner, alert, label):  # noqa: N805 - test double
                self.sent.append((alert, label))

        import tomllib

        self.engine = AlertEngine(
            self.storage, Panel.parse(tomllib.loads(PANEL_TOML)), [Recorder()], cooldown=300
        )

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def test_alert_is_persisted_and_notified_with_panel_label(self):
        self.engine.check(reading(voltage=180.0, ts=1000))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][1], "Кухня · розетки")
        self.assertEqual(self.storage.alerts()[0]["rule"], "voltage_low")

    def test_repeat_within_cooldown_is_suppressed(self):
        self.engine.check(reading(voltage=180.0, ts=1000))
        self.engine.check(reading(voltage=179.0, ts=1100))
        self.assertEqual(len(self.storage.alerts()), 1)

    def test_repeat_after_cooldown_fires_again(self):
        self.engine.check(reading(voltage=180.0, ts=1000))
        self.engine.check(reading(voltage=180.0, ts=1400))
        self.assertEqual(len([a for a in self.storage.alerts() if a["rule"] == "voltage_low"]), 2)

    def test_recovery_is_reported_once(self):
        self.engine.check(reading(voltage=180.0, ts=1000))
        self.engine.check(reading(voltage=230.0, ts=1100))
        self.engine.check(reading(voltage=230.0, ts=1200))
        rules = [a["rule"] for a in self.storage.alerts()]
        self.assertEqual(rules.count("voltage_low_recovered"), 1)

    def test_offline_alert_after_silence(self):
        self.storage.add_reading(reading(ts=1000))
        fired = self.engine.check_offline(["dev1"], now=1000 + 1200)
        self.assertEqual([a.rule for a in fired], ["offline"])
        self.assertEqual(fired[0].severity, "critical")

    def test_fresh_reading_raises_no_offline_alert(self):
        self.storage.add_reading(reading(ts=1000))
        self.assertEqual(self.engine.check_offline(["dev1"], now=1100), [])

    def test_offline_recovery_after_data_returns(self):
        self.storage.add_reading(reading(ts=1000))
        self.engine.check_offline(["dev1"], now=2200)
        self.storage.add_reading(reading(ts=2300))
        fired = self.engine.check_offline(["dev1"], now=2400)
        self.assertEqual([a.rule for a in fired], ["offline_recovered"])


class NotifierTests(unittest.TestCase):
    def test_telegram_posts_message(self):
        class FakeSession:
            def __init__(self):
                self.calls = []

            def post(self, url, json, timeout):
                self.calls.append((url, json))

        session = FakeSession()
        TelegramNotifier("tok", "42", session=session).send(
            Alert("dev1", "voltage_low", "critical", "просадка", 1000), "Кухня"
        )
        url, payload = session.calls[0]
        self.assertIn("bottok/sendMessage", url)
        self.assertEqual(payload["chat_id"], "42")
        self.assertIn("Кухня", payload["text"])

    def test_telegram_failure_does_not_raise(self):
        class Boom:
            def post(self, *a, **k):
                raise RuntimeError("network down")

        TelegramNotifier("t", "c", session=Boom()).send(Alert("d", "r", "info", "m", 1), "L")

    def test_notifiers_from_env_adds_telegram_when_configured(self):
        self.assertEqual(len(notifiers_from_env({})), 1)
        self.assertEqual(len(notifiers_from_env({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"})), 2)


class LocalTests(unittest.TestCase):
    book_data = [
        {
            "id": "d1",
            "name": "RV3",
            "ip": "192.168.1.5",
            "key": "abc",
            "version": "3.3",
            "mapping": {
                "1": {"code": "switch", "values": "{}"},
                "20": {"code": "cur_voltage", "values": '{"scale":1}'},
            },
        }
    ]

    class FakeDevice:
        instances: list["LocalTests.FakeDevice"] = []

        def __init__(self, dev_id, ip, key):
            self.dev_id, self.ip, self.key, self.sets = dev_id, ip, key, []
            LocalTests.FakeDevice.instances.append(self)

        def set_version(self, version):
            self.version = version

        def status(self):
            return {"dps": {"1": True, "20": 2298}}

        def set_value(self, dp, value):
            self.sets.append((dp, value))

    def setUp(self):
        LocalTests.FakeDevice.instances = []
        self.book = LocalDeviceBook(self.book_data)
        self.client = LocalClient(self.book, connector=LocalTests.FakeDevice)

    def test_status_maps_dps_to_codes(self):
        self.assertEqual(
            self.client.status("d1"),
            [{"code": "switch", "value": True}, {"code": "cur_voltage", "value": 2298}],
        )

    def test_reading_normalizes_with_local_scales(self):
        from tuya_energy.meters import parse_specification

        scales = parse_specification(self.client.specification("d1"))
        result = normalize("d1", self.client.status("d1"), scales=scales)
        self.assertAlmostEqual(result.voltage, 229.8)
        self.assertTrue(result.switch)

    def test_send_commands_writes_mapped_dp(self):
        self.client.send_commands("d1", [{"code": "switch", "value": False}])
        self.assertEqual(LocalTests.FakeDevice.instances[0].sets, [(1, False)])

    def test_unknown_datapoint_is_rejected(self):
        with self.assertRaises(LocalError):
            self.client.send_commands("d1", [{"code": "nope", "value": 1}])

    def test_missing_device_raises(self):
        with self.assertRaises(LocalError):
            self.client.status("ghost")

    def test_missing_file_raises_with_hint(self):
        with self.assertRaises(LocalError) as ctx:
            LocalDeviceBook.load("/nonexistent/devices.json")
        self.assertIn("tinytuya wizard", str(ctx.exception))

    def test_device_without_ip_cannot_connect(self):
        client = LocalClient(LocalDeviceBook([{"id": "d2", "key": "k", "mapping": {}}]), connector=LocalTests.FakeDevice)
        with self.assertRaises(LocalError):
            client.status("d2")


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "d.db")
        self.storage.upsert_devices([{"id": "dev1", "name": "RV3 на DIN-рейку 2", "online": True}])
        base = int(time.time()) - 3600
        for i in range(12):
            self.storage.add_reading(
                reading(voltage=225 + i, power=800 + i * 10, energy=10 + i * 0.1, ts=base + i * 300)
            )

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def test_line_chart_without_data_is_graceful(self):
        self.assertIn("нет данных", line_chart([], " В"))

    def test_line_chart_emits_path_and_hover_points(self):
        svg = line_chart([(0, 220.0), (60, 230.0)], " В")
        self.assertIn('class="series"', svg)
        self.assertIn("data-points", svg)
        self.assertIn('class="tip"', svg)

    def test_line_chart_draws_limit_band(self):
        svg = line_chart([(0, 220.0), (60, 230.0)], " В", limits=[198, 253])
        self.assertIn("var(--band)", svg)
        self.assertEqual(svg.count('class="limit"'), 2)

    def test_bar_chart_scales_to_max(self):
        svg = bar_chart([("2026-09-01", 1.0), ("2026-09-02", 2.0)], " кВт·ч")
        self.assertEqual(svg.count('class="bar"'), 2)

    def test_render_includes_device_and_charts(self):
        import tomllib

        html = render(self.storage, Panel.parse(tomllib.loads(PANEL_TOML)), period_label="24h")
        self.assertIn("Кухня · розетки", html)
        self.assertIn("<svg", html)
        self.assertIn("Период: 24h", html)
        self.assertTrue(html.startswith("<!doctype html>"))

    def test_render_escapes_device_names(self):
        self.storage.upsert_devices([{"id": "x", "name": "<script>alert(1)</script>"}])
        html = render(self.storage)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_render_lists_alerts(self):
        self.storage.add_alert(Alert("dev1", "voltage_low", "critical", "просадка 180 В", int(time.time())))
        html = render(self.storage)
        self.assertIn("просадка 180 В", html)
        self.assertIn("критично", html)

    def test_render_survives_empty_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Storage(Path(tmp) / "empty.db") as empty:
                html = render(empty)
        self.assertIn("Нет устройств", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)


PANEL_3PHASE = """
[defaults.limits]
voltage_min = 198
voltage_max = 253

[[device]]
id = "l1"
room = "Дом"
line = "розетки"
phase = "L1"

[[device]]
id = "l2"
room = "Дом"
line = "свет"
phase = "L2"

[[device]]
id = "l3"
room = "Дом"
line = "кухня"
phase = "L3"

[[device]]
id = "main"
room = "Ввод"
line = "питание дома"
role = "main"

[[device]]
id = "water"
line = "полив"
role = "ignore"
"""


class ThreePhaseTests(unittest.TestCase):
    """Three modules on three phases, summed as one household total."""

    def setUp(self):
        import tomllib

        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "p.db")
        self.panel = Panel.parse(tomllib.loads(PANEL_3PHASE))
        self.storage.upsert_devices(
            [
                {"id": "l1", "name": "RV3 1"},
                {"id": "l2", "name": "RV3 2"},
                {"id": "l3", "name": "RV3 3"},
                {"id": "main", "name": "ДОМ питание"},
                {"id": "water", "name": "RAINMATIC"},
            ]
        )
        self.base = int(time.time()) - 3600
        # 1.0 / 2.0 / 3.0 kWh on the three lines; the main meter sees 6.5.
        for device_id, power, start, step in (
            ("l1", 500.0, 100.0, 1.0),
            ("l2", 900.0, 200.0, 2.0),
            ("l3", 300.0, 300.0, 3.0),
            ("main", 1700.0, 400.0, 6.5),
        ):
            for index, energy in enumerate((start, start + step)):
                self.storage.add_reading(
                    reading(device_id, power=power, energy=energy, ts=self.base + index * 600)
                )

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def test_role_decides_what_counts_toward_the_total(self):
        self.assertTrue(self.panel.counts_toward_total("l1", "RV3 1"))
        self.assertFalse(self.panel.counts_toward_total("main", "ДОМ питание"))
        self.assertFalse(self.panel.counts_toward_total("water", "RAINMATIC"))

    def test_short_label_keeps_legends_readable(self):
        self.assertEqual(self.panel.short_label_for("l1", "RV3 1"), "L1 · розетки")
        self.assertEqual(self.panel.short_label_for("zzz", "Чужой"), "Чужой")

    def test_power_axis_never_goes_negative(self):
        from tuya_energy.dashboard import _bounds

        # padding that would dip below zero is clamped for a non-negative series
        self.assertEqual(_bounds([10.0, 100.0])[0], 0.0)
        # padding that stays above zero is left alone, so the plot keeps its detail
        self.assertGreater(_bounds([100.0, 300.0])[0], 0.0)
        # a genuinely negative series still gets its padding
        self.assertLess(_bounds([-5.0, 5.0])[0], -5.0)

    def test_phase_is_read_from_the_map(self):
        self.assertEqual(self.panel.phase_for("l2", "RV3 2"), "L2")
        self.assertIsNone(self.panel.phase_for("main", "ДОМ питание"))

    def test_combined_power_sums_lines_within_a_bucket(self):
        combined = self.storage.combined_power(["l1", "l2", "l3"], bucket=3600)
        self.assertTrue(combined)
        self.assertAlmostEqual(combined[0][1], 1700.0, places=1)

    def test_combined_power_of_no_devices_is_empty(self):
        self.assertEqual(self.storage.combined_power([], bucket=60), [])

    def test_power_series_is_bucketed_per_device(self):
        series = self.storage.power_series("l2", bucket=3600)
        self.assertTrue(all(value == 900.0 for _, value in series))

    def test_combined_daily_energy_adds_lines_up(self):
        daily = self.storage.combined_daily_energy(["l1", "l2", "l3"])
        self.assertAlmostEqual(sum(value for _, value in daily), 6.0, places=2)

    def test_dashboard_totals_exclude_the_main_meter(self):
        html = render(self.storage, self.panel, period_label="24h")
        # 1.0 + 2.0 + 3.0 kWh from the lines, not 6.5 from the main meter
        self.assertIn("6.00", html)
        self.assertIn("Дом целиком", html)
        self.assertIn("сумма по 3 линиям", html)

    def test_dashboard_reports_the_main_meter_separately(self):
        html = render(self.storage, self.panel)
        self.assertIn("По вводу", html)
        self.assertIn("расхождение +0.50", html)

    def test_dashboard_shows_per_phase_breakdown_and_legend(self):
        html = render(self.storage, self.panel)
        self.assertIn("Расход по фазам", html)
        self.assertIn("Перекос фаз", html)
        self.assertIn("Мощность по линиям", html)
        self.assertIn("L1 · розетки", html)

    def test_ignored_device_gets_no_card(self):
        html = render(self.storage, self.panel)
        self.assertNotIn("RAINMATIC", html)

    def test_more_lines_than_slots_fold_into_other(self):
        for extra in ("x1", "x2"):
            self.storage.upsert_devices([{"id": extra, "name": f"Линия {extra}"}])
            self.storage.add_reading(reading(extra, power=100.0, energy=1.0, ts=self.base))
        html = render(self.storage, self.panel)
        self.assertIn("прочие", html)
