"""IRSA catch-up date selection and cross-process-stable lock keys."""
import subprocess
import sys
from datetime import date

from scheduler.main import missing_irsa_dates, pipeline_lock_key


def test_missing_dates_oldest_first_includes_today():
    today = date(2026, 12, 9)
    present = {date(2026, 12, 8), date(2026, 12, 6)}
    got = missing_irsa_dates(present, today, days=4)
    assert got == [date(2026, 12, 5), date(2026, 12, 7), date(2026, 12, 9)]


def test_nothing_missing_when_all_present():
    today = date(2026, 12, 9)
    present = {date(2026, 12, d) for d in range(1, 10)}
    assert missing_irsa_dates(present, today, days=8) == []


def test_lock_key_is_stable_across_processes():
    code = "from scheduler.main import pipeline_lock_key; print(pipeline_lock_key('IRSA'))"
    outs = {
        subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={**__import__('os').environ, "PYTHONHASHSEED": seed}).stdout.strip()
        for seed in ("1", "2")
    }
    assert outs == {str(pipeline_lock_key("IRSA"))}
    assert 0 <= pipeline_lock_key("IRSA") < 2**31
