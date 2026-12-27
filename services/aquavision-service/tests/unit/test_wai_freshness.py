"""WAI must be fresh only after a real GEE fetch, and say STALE otherwise.

run_pipeline.main() runs for real here; only the database calls and the stage
subprocesses are replaced.
"""
import importlib.util
import json
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ML_ROOT = Path(__file__).resolve().parents[3] / "ml-pipeline"
sys.path.append(str(ML_ROOT))  # last, so it cannot shadow this service's packages

from gee import credentials, fetch_state  # noqa: E402


def _load(name):
    # by file: this service has its own "scripts" package
    spec = importlib.util.spec_from_file_location(
        f"wai_{name}", ML_ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rp = _load("run_pipeline")
sync = _load("sync_indicators")

NOW = datetime.now(timezone.utc)
PUBLISHING = ["sync_indicators", "compute_spi", "predict_weekly", "run_risk_alerts"]


@pytest.fixture
def pipe(monkeypatch, tmp_path):
    """The pipeline with a key, an old CSV and stages that all succeed."""
    key = tmp_path / "key.json"
    key.write_text(json.dumps({"client_email": "a@b", "private_key": "k"}))
    monkeypatch.setenv("GEE_SERVICE_ACCOUNT_FILE", str(key))
    csv = tmp_path / "region_features.csv"
    csv.write_text("old")
    p = SimpleNamespace(key=key, csv=csv, ran=[], skipped={}, stale=[], final={}, fail={}, outputs={})

    def run_stage(run_pk, run_id, stage, module=None, env_extra=None):
        p.ran.append(stage)
        failed = stage in p.fail
        if stage == "gee_fetch" and not failed:
            csv.write_text("fetched")
            import os
            os.utime(csv, (1, 1))  # any mtime other than before
        return {"status": "FAILED" if failed else "SUCCESS", "records_read": 0,
                "records_written": 0, "records_skipped": 0, "warning_count": 0,
                "error_count": int(failed), "output": p.fail.get(stage, "")}

    class Conn:
        def execute(self, *a, **k):
            return SimpleNamespace(scalar=lambda: None)

        def close(self):
            pass

    @contextmanager
    def connect():
        yield Conn()

    class Eng:
        def connect(self):
            ctx = connect()
            conn = Conn()
            conn.__class__ = type("C", (Conn,), {
                "__enter__": lambda s: ctx.__enter__(), "__exit__": lambda s, *a: None})
            return conn

    monkeypatch.setattr(rp, "RAW_CSV", csv)
    monkeypatch.setattr(rp, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(rp, "engine", lambda: Eng())
    monkeypatch.setattr(rp, "sweep_stale_runs", lambda: 0)
    monkeypatch.setattr(rp, "acquire_lock", lambda c: True)
    monkeypatch.setattr(rp, "release_lock", lambda c: None)
    monkeypatch.setattr(rp, "create_run", lambda t: (1, "RUN-T"))
    monkeypatch.setattr(rp, "update_run", lambda pk, **f: p.final.update(f))
    monkeypatch.setattr(rp, "run_stage", run_stage)
    monkeypatch.setattr(rp, "record_skipped_stage",
                        lambda pk, rid, stage, log, reason: p.skipped.update({stage: reason}))
    monkeypatch.setattr(rp, "mark_latest_stale",
                        lambda table="water_indicators_weekly": p.stale.append(table) or 21)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["run_pipeline", *args])
        try:
            rp.main()
        except SystemExit as exc:
            return exc.code
        return 0

    p.run = run
    return p


def _assert_stale_and_nothing_published(p, code):
    assert code == 1  # the scheduler must record FAILED and retry
    assert p.final["status"] == "FAILED"
    assert p.stale == ["water_indicators_weekly"]
    assert not set(p.ran) & set(PUBLISHING)
    assert set(PUBLISHING) <= set(p.skipped)


def test_missing_key_is_stale_not_a_crash(pipe):
    pipe.key.unlink()
    code = pipe.run("--with-fetch")
    _assert_stale_and_nothing_published(pipe, code)
    assert pipe.ran == []
    assert "no GEE service-account key" in pipe.final["error_message"]


def test_oauth_login_does_not_count_as_a_key(pipe, monkeypatch):
    # The old check passed on these, then the fetchers failed on the real key.
    pipe.key.unlink()
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "x")
    monkeypatch.setenv("EARTHENGINE_TOKEN", "x")
    _assert_stale_and_nothing_published(pipe, pipe.run("--with-fetch"))


def test_invalid_key_gives_the_real_reason(pipe):
    pipe.fail["gee_fetch"] = "Traceback\ninvalid_grant: Invalid JWT Signature.\n"
    code = pipe.run("--with-fetch")
    _assert_stale_and_nothing_published(pipe, code)
    assert "Invalid JWT Signature" in pipe.final["error_message"]


def test_key_file_without_key_fields_is_rejected_without_leaking(pipe):
    pipe.key.write_text('{"refresh_token": "SECRET"}')
    problem = credentials.credential_problem()
    assert "not a GEE service-account key" in problem and "SECRET" not in problem


def test_rejected_key_never_reaches_the_logs(pipe):
    # Google's library puts the whole key into its error message.
    import traceback
    pipe.key.write_text(json.dumps({
        "client_email": "a@b.c", "private_key": "TOP-SECRET",
        "token_uri": "https://oauth2.googleapis.com/token"}))
    pytest.importorskip("ee")
    with pytest.raises(RuntimeError, match="was rejected") as err:
        credentials.initialize()
    shown = "".join(traceback.format_exception(err.value))
    assert "TOP-SECRET" not in shown


def test_empty_soil_moisture_answer_keeps_the_old_value(tmp_path, monkeypatch):
    from gee import fetch_smap
    csv = tmp_path / "r.csv"
    csv.write_text("region_id,month,sm_rootzone,sm_surface\n1,2026-11-01,0.21,0.18\n")
    monkeypatch.setattr(fetch_smap, "RAW_CSV", csv)
    monkeypatch.setattr(fetch_smap, "load_regions",
                        lambda: [{"id": 1, "name": "x", "lat": 30.0, "lon": 70.0}])
    monkeypatch.setattr(fetch_smap, "fetch_soil_moisture", lambda *a: {})
    monkeypatch.setattr(fetch_smap.time, "sleep", lambda s: None)
    fetch_smap.main()
    assert csv.read_text().splitlines()[1] == "1,2026-11-01,0.21,0.18"


def test_month_without_soil_readings_is_missing_not_zero(monkeypatch):
    from gee import fetch_smap
    body = {"hourly": {"time": ["2026-12-01T00:00"], "soil_moisture_0_to_7cm": [None],
                       "soil_moisture_7_to_28cm": [None]}}
    monkeypatch.setattr(fetch_smap.requests, "get", lambda *a, **k: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: body))
    got = fetch_smap.fetch_soil_moisture(30, 70, "2026-12-01", "2026-12-02")
    assert got == {"2026-12": {"sm_surface": None, "sm_rootzone": None}}


def test_successful_fetch_publishes_and_records_the_time(pipe):
    assert pipe.run("--with-fetch") == 0
    assert pipe.stale == [] and pipe.skipped == {}
    assert pipe.final["status"] == "SUCCESS"
    assert set(PUBLISHING) <= set(pipe.ran)
    assert abs((fetch_state.last_fetch(pipe.csv) - NOW).total_seconds()) < 900


def test_scheduled_run_never_trains(pipe):
    pipe.run("--with-fetch")
    assert not {"build_dataset", "train_wai", "train_anomaly"} & set(pipe.ran)


@pytest.mark.parametrize("args", [(), ("--stage", "sync_indicators"), ("--stage", "predict_weekly")])
def test_age_gate_also_covers_runs_without_fetch(pipe, args):
    fetch_state.record_fetch(pipe.csv, NOW - timedelta(days=17))
    assert pipe.run(*args) == 1
    assert pipe.stale == ["water_indicators_weekly"]
    assert not set(pipe.ran) & set(PUBLISHING)
    assert "17.0 days ago" in pipe.final["error_message"]


def test_recent_fetch_allows_a_run_without_fetch(pipe):
    fetch_state.record_fetch(pipe.csv, NOW - timedelta(days=2))
    assert pipe.run() == 0
    assert pipe.stale == []


def test_surface_water_failure_is_flagged_and_wai_still_publishes(pipe):
    pipe.fail["fetch_surface_water"] = "boom"
    assert pipe.run("--with-fetch") == 0
    assert pipe.stale == ["surface_water_weekly"]
    assert {"sync_surface_water", "propagate_surface_water"} <= set(pipe.skipped)
    assert "predict_weekly" in pipe.ran
    assert pipe.final["status"] == "PARTIAL_SUCCESS"


def test_failed_stage_stops_the_later_ones(pipe):
    pipe.fail["sync_indicators"] = "db error"
    assert pipe.run("--with-fetch") == 1
    assert "predict_weekly" not in pipe.ran


def test_busy_lock_is_not_a_success(pipe, monkeypatch):
    monkeypatch.setattr(rp, "acquire_lock", lambda c: False)
    assert pipe.run("--with-fetch") == rp.EXIT_BUSY


def test_swapped_csv_loses_its_fetch_time(tmp_path):
    # A rebuilt container used to bring back the image's old CSV.
    csv = tmp_path / "region_features.csv"
    csv.write_text("new")
    fetch_state.record_fetch(csv, NOW)
    assert fetch_state.last_fetch(csv) == NOW
    csv.write_text("old copy from the image")
    assert fetch_state.last_fetch(csv) is None


def test_interrupted_write_keeps_the_old_csv(tmp_path):
    csv = tmp_path / "x.csv"
    csv.write_text("old")
    with pytest.raises(RuntimeError):
        with fetch_state.atomic_write(csv) as fh:
            fh.write("half")
            raise RuntimeError("killed")
    assert csv.read_text() == "old" and list(tmp_path.iterdir()) == [csv]


def test_current_month_is_not_observed_in_the_future():
    feats = pd.DataFrame({
        "region_id": [1, 1], "month": ["2026-11-01", "2026-12-01"],
        "rainfall_mm": [10.0, float("nan")], "et_mm": [20.0, float("nan")],
        "water_extent": [-1.0, -1.0], "ndvi": [0.3, 0.3],
        "sm_rootzone": [0.2, 0.2], "sm_surface": [0.2, 0.2],
    })
    rows, _ = sync.build_rows(feats, [1], datetime(2026, 12, 26, 8, tzinfo=timezone.utc))
    assert [str(r["source_observed_at"].date()) for r in rows] == ["2026-11-30", "2026-12-26"]
    assert [r["quality_status"] for r in rows] == ["VALID", "PARTIAL"]


@pytest.mark.parametrize("days, quality, stale", [
    (1, "PARTIAL", False), (1, "STALE", True), (18, "VALID", True), (None, "VALID", True)])
def test_api_measures_freshness_from_the_last_fetch(days, quality, stale):
    from application.use_cases.get_wai_today import fetch_is_stale
    at = None if days is None else NOW - timedelta(days=days)
    assert fetch_is_stale(at, quality, NOW) is stale


def test_deploy_files_keep_key_and_csv_out_of_the_image():
    root = Path(__file__).resolve().parents[4]
    ignore = (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "**/service-account*.json" in ignore and "services/ml-pipeline/Data" in ignore
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert ":/run/secrets/gee:ro" in compose
    assert "- ./services/ml-pipeline/Data:/ml-pipeline/Data\n" in compose


def _drop(times):
    """An OperationalError for the first `times` calls, then success."""
    from sqlalchemy.exc import OperationalError
    left = [times]

    def call(*a, **k):
        if left[0]:
            left[0] -= 1
            raise OperationalError("x", {}, Exception("could not translate host name"))
        return "written"
    return call


def test_one_lost_connection_does_not_throw_the_run_away(monkeypatch):
    monkeypatch.setattr(rp, "wait_for_db", lambda *a: True)
    assert rp.survives_drops(_drop(1))() == "written"


def test_a_database_that_stays_down_still_fails(monkeypatch):
    from sqlalchemy.exc import OperationalError
    monkeypatch.setattr(rp, "wait_for_db", lambda *a: False)
    with pytest.raises(OperationalError):
        rp.survives_drops(_drop(1))()


@pytest.mark.parametrize("message, tries, status", [
    ("could not translate host name", 2, "SUCCESS"),   # network: try again
    ("Failed to resolve 'oauth2.googleapis.com'", 2, "SUCCESS"),
    ("KeyError: rainfall_mm", 1, "FAILED"),            # real bug: do not
])
def test_only_a_network_loss_repeats_a_stage(monkeypatch, tmp_path, message, tries, status):
    ran = []

    def fake(cmd, stdout, **k):
        ran.append(cmd)
        if len(ran) == 1:
            stdout.write(message)
        return SimpleNamespace(returncode=1 if len(ran) == 1 else 0)

    monkeypatch.setattr(rp, "LOG_DIR", tmp_path)
    monkeypatch.setattr(rp.subprocess, "run", fake)
    monkeypatch.setattr(rp, "wait_for_db", lambda *a: True)
    monkeypatch.setattr(rp, "record_stage", lambda *a: None)
    paused = []
    monkeypatch.setattr(rp.time, "sleep", paused.append)
    got = rp.run_stage(1, "RUN-T", "sync_indicators")
    assert (len(ran), got["status"]) == (tries, status)
    assert paused == [rp.RETRY_PAUSE] * (tries - 1)


def test_an_open_connection_does_not_prove_the_network_is_back(monkeypatch):
    """27 Dec: the pool still answered while every new stage failed on DNS."""
    monkeypatch.setattr(rp, "_engine", SimpleNamespace(connect=lambda: pytest.fail("used the pool")))
    monkeypatch.setattr(rp, "DB_URL", "postgresql+psycopg2://x:x@127.0.0.1:1/x")
    assert rp.wait_for_db(limit=0) is False
