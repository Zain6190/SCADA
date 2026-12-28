"""Soft OT replay: new official days arrive, any day can be opened, one reset."""
from datetime import date
from types import SimpleNamespace

import pytest

from infrastructure.ot import persist
from ot_runtime.runtime import OtRuntime
from ot_runtime.series import OfficialDay

DAYS = [date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 27)]


def series(days):
    return [OfficialDay(observed_on=d, asset_id=a, level_ft=490.0, inflow_cusecs=50_000.0 + 1000 * i,
                        outflow_cusecs=40_000.0 + 1000 * i, canal_offtake_cusecs=10_000.0)
            for i, d in enumerate(days) for a in (1, 5)]


@pytest.fixture
def rt():
    runtime = OtRuntime(sim_minutes=15)
    runtime.load_series(series(DAYS))
    return runtime


def row(runtime, asset_id):
    return next(r for r in runtime.process_view() if r["asset_id"] == asset_id)


@pytest.mark.parametrize("target,lands_on,position", [
    (DAYS[1], DAYS[1], 2),
    (date(2026, 12, 26), DAYS[1], 2),  # no report that day: the one before it
    (date(2026, 1, 1), DAYS[0], 1),
    (date(2027, 1, 1), DAYS[2], 3),
])
def test_goto_any_day(rt, target, lands_on, position):
    assert rt.goto(target) and rt.cursor == lands_on
    assert rt.coverage()["position"] == position
    assert row(rt, 5)["ot"]["outflow_cusecs"] == 40_000 + 1000 * (position - 1)


def test_goto_without_a_series_is_refused():
    assert not OtRuntime().goto(DAYS[0]) and not OtRuntime().rewind()


def test_reset_puts_a_barrage_back_on_any_replay_day(rt):
    official_gate = row(rt, 5)["official"]["gate_pct_derived"]
    rt.set_setpoint(5, "AO.gate_cmd_pct", 5)
    rt.inject_fault(5, "comms_down")
    rt.tick(advance=False)
    assert row(rt, 5)["mode"] == "SCENARIO"
    rt.reset_to_official(5)
    after = row(rt, 5)
    assert after["mode"] == "TRACK" and after["comms_ok"] and after["interlock_reasons"] == []
    assert after["ot"]["gate_cmd_pct"] == official_gate
    assert after["ot"]["outflow_cusecs"] == after["official"]["outflow_cusecs"]
    rt.tick(advance=False)
    assert row(rt, 5)["mode"] == "TRACK"


def test_reset_leaves_other_stations_alone(rt):
    rt.inject_fault(1, "inflow_surge")
    rt.inject_fault(5, "comms_down")
    rt.reset_to_official(1)
    assert row(rt, 1)["mode"] == "TRACK" and row(rt, 1)["ot"]["outflow_cusecs"] == 40_000
    assert row(rt, 5)["mode"] == "SCENARIO"
    with pytest.raises(ValueError):
        rt.reset_to_official(99)


def db_with(count):
    return SimpleNamespace(execute=lambda q: SimpleNamespace(scalar=lambda: count))


@pytest.mark.parametrize("start,expected", [(DAYS[2], date(2026, 12, 28)), (DAYS[0], DAYS[0])])
def test_new_day_reaches_a_running_api(rt, monkeypatch, start, expected):
    rt.goto(start)
    longer = series(DAYS + [date(2026, 12, 28)])
    monkeypatch.setattr(persist, "load_process_series", lambda r, db: r.load_series(longer))
    assert persist.refresh_series(rt, db_with(4))
    assert rt.cursor == expected and len(rt.dates) == 4
    assert not persist.refresh_series(rt, db_with(4))


def test_comms_shown_is_the_simulator_state():
    from presentation.http.routers.ot import _device_payload

    device = SimpleNamespace(id=1, device_code="RTU-TARBELA", kind="RTU", asset_id=1, scan_ms=1, publish_s=1,
                             is_active=True, comms_ok=True, last_scan_at=None, notes=None)
    assert _device_payload(device, None, {"comms_ok": False})["comms_ok"] is False


def test_a_second_request_waits_for_the_first_load(monkeypatch):
    """After a restart the page showed "Day 1 of 0" while the days were loading."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    started = threading.Event()

    def slow_load(runtime, db=None):
        started.set()
        time.sleep(0.2)
        runtime.load_series(series(DAYS))
        return True

    def slow_restore(runtime, db=None):
        time.sleep(0.2)
        runtime.goto(DAYS[1])

    monkeypatch.setattr(persist, "_RUNTIME", None)
    monkeypatch.setattr(persist, "load_process_series", slow_load)
    monkeypatch.setattr(persist, "restore_runtime_state", slow_restore)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(lambda: persist.get_runtime().coverage())
        started.wait(2)
        second = pool.submit(lambda: persist.get_runtime().coverage())
        for got in (first.result(5), second.result(5)):
            assert got["days"] == 3 and got["position"] == 2
