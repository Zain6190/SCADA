# Soft OT tick: replay rewind, unchanged-tick skipping, and auto-tick default.
# No database: the persist helpers are exercised against in-memory fakes.
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "ot-runtime"))

from ot_runtime.runtime import OtRuntime
from ot_runtime.series import OfficialDay

from infrastructure.ot import persist


def _series(days: int = 3):
    start = date(2026, 9, 1)
    out = []
    for i in range(days):
        for asset_id in range(1, 12):
            out.append(OfficialDay(
                observed_on=start + timedelta(days=i),
                asset_id=asset_id,
                level_ft=20.0 + i,
                inflow_cusecs=50_000.0 + i,
                outflow_cusecs=40_000.0 + i,
                discharge_cusecs=40_000.0 + i,
            ))
    return out


class _FakeDb:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


class TestRewind(unittest.TestCase):
    def test_rewind_returns_cursor_to_first_day(self):
        rt = OtRuntime()
        rt.load_series(_series(3))
        rt.tick()
        rt.tick()
        self.assertTrue(rt.coverage()["holding_latest"])
        self.assertTrue(rt.rewind())
        self.assertEqual(rt.cursor, date(2026, 9, 1))
        self.assertFalse(rt.coverage()["holding_latest"])
        # Ticking again walks forward through the days.
        result = rt.tick()
        self.assertEqual(result.cursor, "2026-09-02")

    def test_rewind_without_series_is_refused(self):
        self.assertFalse(OtRuntime().rewind())

    def test_holding_latest_repeats_the_same_timestamp(self):
        # The reason tick looked broken: once on the last day, every tick
        # publishes the same observed_at, which the DB rejects as duplicates.
        rt = OtRuntime()
        rt.load_series(_series(2))
        rt.tick()
        first = {r.observed_at for r in rt.tick().published}
        second = {r.observed_at for r in rt.tick().published}
        self.assertEqual(first, second)


class TestTagValueDedup(unittest.TestCase):
    def setUp(self):
        persist._LAST_TAG_VALUES.clear()
        self.device = SimpleNamespace(id=1, device_code="PLC-TEST")
        self.tags = {
            "AI.level_ft": SimpleNamespace(id=10),
            "AI.gate_pos_pct": SimpleNamespace(id=11),
        }
        self.when = datetime(2026, 9, 1, tzinfo=timezone.utc)

    def tearDown(self):
        persist._LAST_TAG_VALUES.clear()

    def test_unchanged_values_are_not_rewritten(self):
        db = _FakeDb()
        values = {"AI.level_ft": 640.0, "AI.gate_pos_pct": 20.0}
        self.assertEqual(persist._write_tag_values(db, self.device, values, "VALID", self.when, tags=self.tags), 2)
        self.assertEqual(persist._write_tag_values(db, self.device, values, "VALID", self.when, tags=self.tags), 0)
        changed = {"AI.level_ft": 640.0, "AI.gate_pos_pct": 25.0}
        self.assertEqual(persist._write_tag_values(db, self.device, changed, "VALID", self.when, tags=self.tags), 1)
        self.assertEqual(len(db.added), 3)

    def test_none_values_are_skipped(self):
        db = _FakeDb()
        n = persist._write_tag_values(db, self.device, {"AI.level_ft": None}, "VALID", self.when, tags=self.tags)
        self.assertEqual(n, 0)
        self.assertEqual(db.added, [])


class TestAlertEvaluationSkip(unittest.TestCase):
    def setUp(self):
        persist._LAST_OT_ALERT_KEY = None

    def tearDown(self):
        persist._LAST_OT_ALERT_KEY = None

    def _rows(self, mode="TRACK"):
        return [{
            "asset_id": 4,
            "device_code": "PLC-KALABAGH",
            "mode": mode,
            "official_on": "2026-10-06",
            "interlock_reasons": [],
            "official_outflow": 1.0,
            "scenario_outflow": 2.0,
        }]

    def test_unchanged_process_view_skips_the_database(self):
        with mock.patch("infrastructure.thresholds.engine.evaluate_ot_process", return_value={"created": 0}) as ev:
            persist._evaluate_ot_alerts_if_changed(self._rows())
            persist._evaluate_ot_alerts_if_changed(self._rows())
            self.assertEqual(ev.call_count, 1)
            persist._evaluate_ot_alerts_if_changed(self._rows(mode="SCENARIO"))
            self.assertEqual(ev.call_count, 2)

    def test_scenario_numbers_changing_do_not_retrigger(self):
        rows_a = self._rows(mode="SCENARIO")
        rows_b = self._rows(mode="SCENARIO")
        rows_b[0]["scenario_outflow"] = 99.0
        with mock.patch("infrastructure.thresholds.engine.evaluate_ot_process", return_value={}) as ev:
            persist._evaluate_ot_alerts_if_changed(rows_a)
            persist._evaluate_ot_alerts_if_changed(rows_b)
            self.assertEqual(ev.call_count, 1)

    def test_failed_evaluation_is_retried_next_tick(self):
        with mock.patch("infrastructure.thresholds.engine.evaluate_ot_process", side_effect=RuntimeError("db down")):
            with self.assertRaises(RuntimeError):
                persist._evaluate_ot_alerts_if_changed(self._rows())
        self.assertIsNone(persist._LAST_OT_ALERT_KEY)


class TestOtProcessAlerts(unittest.TestCase):
    """evaluate_ot_process: one lookup for open alerts, no flood model."""

    def test_one_lookup_and_no_flood_classification(self):
        from infrastructure.thresholds import engine

        open_alert = SimpleNamespace(id=7, asset_id=4, alert_type="OT_SCENARIO", status="NEW", resolved_at=None)
        db = mock.MagicMock()
        db.execute.return_value.scalars.return_value = [open_alert]
        candidates = [
            {"asset_id": 4, "alert_type": "OT_SCENARIO", "active": False},
            {"asset_id": 4, "alert_type": "OT_INTERLOCK", "active": True, "severity": "Warning", "message": "m"},
            {"asset_id": 5, "alert_type": "OT_INTERLOCK", "active": False},
        ]
        with mock.patch("ot_runtime.series.ot_alert_candidates", return_value=candidates), \
                mock.patch.object(engine, "_create_alert") as create:
            outcome = engine.evaluate_ot_process([], db=db)
        self.assertEqual(db.execute.call_count, 1)
        self.assertEqual(outcome, {"created": 1, "resolved": 1})
        self.assertEqual(open_alert.status, engine.STATUS_RESOLVED)
        self.assertIs(create.call_args.kwargs.get("classify_flood"), False)


class TestAutoTickDefault(unittest.TestCase):
    def test_auto_tick_is_off_by_default(self):
        from config.settings import Settings

        s = Settings(_env_file=None)
        self.assertFalse(s.SOFT_OT_AUTO_TICK)
        self.assertGreaterEqual(s.SOFT_OT_TICK_SECONDS, 15)


if __name__ == "__main__":
    unittest.main()
