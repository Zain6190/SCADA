"""FFD bulletins with rising/falling forecasts, and FFD days in the Soft OT dataset."""
from datetime import date
from types import SimpleNamespace

import pytest

from infrastructure.ingestion import pmd_scraper
from infrastructure.ingestion.pmd_scraper import split_inflow_outflow_forecast
from scripts import collect_ot_dataset as dataset


# Cell text exactly as printed on the 20 and 22 August 2026 bulletins.
@pytest.mark.parametrize("cell, expected", [
    ("145.8127.6140 F 80", (145.8, 127.6, "140 F 80")),          # Marala
    ("104.396.7100 R150 F 80", (104.3, 96.7, "100 R 150 F 80")),  # Khanki
    ("58.939.460 R 150 F 90", (58.9, 39.4, "60 R 150 F 90")),     # Qadirabad
    ("407.5399.2420 F 350", (407.5, 399.2, "420 F 350")),         # Kalabagh
    ("338.9318.0340 R 380", (338.9, 318.0, "340 R 380")),         # Taunsa
])
def test_rising_falling_forecasts_keep_the_station(cell, expected):
    assert split_inflow_outflow_forecast(cell) == expected


@pytest.mark.parametrize("cell, expected", [
    ("46.072.540 - 60", (46.0, 72.5, "40 - 60")),
    ("1150.01100.01000-1200", (1150.0, 1100.0, "1000 - 1200")),
    ("17.47.0No. sig. change", (17.4, 7.0, "No sig. change")),
])
def test_other_forecasts_unchanged(cell, expected):
    assert split_inflow_outflow_forecast(cell) == expected


def test_missing_outflow_is_still_rejected():
    assert split_inflow_outflow_forecast("8.2\u2014No sig. change")[:2] == (None, None)


def _collect(monkeypatch, tmp_path, observations, days=()):
    # Downloaded on 25 December, but the bulletin inside is dated 15 October.
    (tmp_path / "FFD_25-12-2026.html").write_text("page", encoding="utf-8")
    monkeypatch.setattr(dataset, "FFD_DIR", tmp_path)
    monkeypatch.setattr(
        pmd_scraper.PMDScraper, "parse_flood_bulletin",
        lambda self, html, target_date=None: observations,
    )
    return {(d.observed_on, d.asset_id): d for d in dataset.apply_ffd_archive(list(days))}


def _obs(name, inflow, outflow):
    return SimpleNamespace(
        station_name=name, observed_at=date(2026, 10, 15),
        inflow_cusecs=inflow, outflow_cusecs=outflow,
    )


def test_dataset_uses_bulletin_date_and_real_outflow(monkeypatch, tmp_path):
    days = _collect(monkeypatch, tmp_path, [_obs("Chenab @ Marala", 12900.0, 4000.0)])
    assert list(days) == [(date(2026, 10, 15), 10)]
    day = days[(date(2026, 10, 15), 10)]
    assert (day.inflow_cusecs, day.outflow_cusecs) == (12900.0, 4000.0)


def test_dataset_keeps_irsa_values(monkeypatch, tmp_path):
    irsa = dataset.OfficialDay(
        observed_on=date(2026, 10, 15), asset_id=10, inflow_cusecs=13000.0,
        outflow_cusecs=4139.0, discharge_cusecs=4139.0,
    )
    days = _collect(monkeypatch, tmp_path, [_obs("Chenab @ Marala", 12900.0, 4000.0)], [irsa])
    day = days[(date(2026, 10, 15), 10)]
    assert (day.inflow_cusecs, day.outflow_cusecs, day.source_authority) == (13000.0, 4139.0, "IRSA")
