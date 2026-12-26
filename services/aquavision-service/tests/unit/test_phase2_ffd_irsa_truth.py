# Phase 2: FFD + IRSA data-truth golden tests.
# Fixtures are small synthetic texts modelled on the real 15-Oct-2026 FFD
# bulletin and 24-Dec-2026 IRSA report (values from the live audit).
import os
import sys
import unittest
from datetime import date, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# httpx (imported by pmd_scraper) chokes on some proxy env values in CI.
for _k in ("no_proxy", "NO_PROXY"):
    os.environ.pop(_k, None)

from infrastructure.ingestion.pmd_scraper import (  # noqa: E402
    PMDScraper, parse_bulletin_metadata, split_inflow_outflow_forecast,
)
from infrastructure.ingestion.irsa_scraper import (  # noqa: E402
    IRSAParser, parse_printed_date,
)
from infrastructure.ingestion.irsa_ingest import (  # noqa: E402
    _obs_to_row, bulletin_observed_at,
)
from infrastructure.ingestion.irsa_scraper import IRSAObservation  # noqa: E402

FFD_HTML = """
<html><body>
DAILY FLOOD BULLETIN 15-OCT-2026 Issued: 15 Oct 2026, 11:00
FLOOD FORECAST OF GAUGING STATIONS (IN THOUSANDS OF CUSECS)
RIVERS Stations Actual Observations at 0600 PST
Quantitative Forecast for Next 24-hrs (Inflow)
Qualitative Forecasted Flood Level (Inflow)
Max Flood Peaks (In Thousands of Cusecs) Inflow Outflow Historical Flood Season 2026
INDUSTarbela44.040.040 - 50Below Low832.0EH (2010)343.0
INDUSKalabagh30.028.0No sig. changeLow950.0EH (1942)464.1
INDUSSukkur12.012.0No sig. changeMedium1166.6EH (1986)369.5
CHENABPunjnad10.50.0No sig. changeBelow Low802.5EH (1973)146.6
CHENABTrimmu900.0850.0No sig. changeVery High944.3EH (1928)193.8
RAVIJassar1150.01100.0900 - 1000Exceptionally High680.0EH (1955)36.2
Spatial: Isolated
</body></html>
"""


class TestFFDBulletinTruth(unittest.TestCase):
    def setUp(self):
        self.obs = PMDScraper().parse_flood_bulletin(FFD_HTML)
        self.by_name = {o.station_name: o for o in self.obs}

    def test_bulletin_date_parsed_not_today(self):
        self.assertTrue(self.obs)
        for o in self.obs:
            self.assertEqual(o.observed_at, date(2026, 10, 15))

    def test_metadata_issued_and_obs_time(self):
        meta = parse_bulletin_metadata(
            "DAILY FLOOD BULLETIN 15-OCT-2026 Issued: 15 Oct 2026, 11:00 "
            "Actual Observations at 0600 PST")
        self.assertEqual(meta.bulletin_date, date(2026, 10, 15))
        self.assertEqual(meta.issued_at.hour, 11)
        self.assertEqual(meta.observation_time.hour, 6)

    def test_unparseable_date_raises(self):
        with self.assertRaises(ValueError):
            parse_bulletin_metadata("no date on this page")

    def test_wrong_requested_date_raises(self):
        with self.assertRaises(ValueError):
            PMDScraper().parse_flood_bulletin(FFD_HTML, date(2026, 12, 25))

    def test_outflow_not_stored_as_gauge(self):
        sukkur = self.by_name["Sukkur Barrage"]
        self.assertIsNone(sukkur.gauge_level_ft)
        self.assertEqual(sukkur.inflow_cusecs, 12000)
        self.assertEqual(sukkur.outflow_cusecs, 12000)
        self.assertEqual(sukkur.forecast_range, "No sig. change")

    def test_punjnad_spelling_captured_as_panjnad(self):
        self.assertIn("Panjnad", self.by_name)
        self.assertEqual(self.by_name["Panjnad"].inflow_cusecs, 10500)

    def test_status_severity_not_downgraded(self):
        self.assertEqual(self.by_name["Trimmu"].flood_status, "VERY_HIGH")
        self.assertEqual(self.by_name["Jassar"].flood_status, "EXCEPTIONALLY_HIGH")
        self.assertEqual(self.by_name["Sukkur Barrage"].flood_status, "MEDIUM")

    def test_number_splitting(self):
        self.assertEqual(split_inflow_outflow_forecast("46.072.540 - 50"),
                         (46.0, 72.5, "40 - 50"))
        self.assertEqual(split_inflow_outflow_forecast("1150.01100.0900 - 1000"),
                         (1150.0, 1100.0, "900 - 1000"))
        self.assertEqual(split_inflow_outflow_forecast("0.10.10.1 - 0.2"),
                         (0.1, 0.1, "0.1 - 0.2"))

    def test_no_sig_change_spellings_in_real_bulletin(self):
        """Station lines verbatim from the live 15-Oct-2026 bulletin.

        It prints "No. sig. change" for most stations and "No sig. change"
        for others; the first spelling used to drop the station entirely.
        """
        html = (
            "<html><body>DAILY FLOOD BULLETIN 15-OCT-2026 "
            "Actual Observations at 0600 PST"
            "INDUSTarbela44.055.240 - 45Below Low832.0EH (2010)343.0"
            "INDUSKalabagh50.644.7No. sig. changeBelow Low950.0EH (1942)464.1"
            "INDUSChashma58.451.2No. sig. changeBelow Low1038.9EH (2010)378.6"
            "INDUSTaunsa70.254.4No. sig. changeBelow Low960.0VH (2010)386.3"
            "INDUSGuddu56.549.1No. sig. changeBelow Low1199.7EH (1976)426.9"
            "INDUSSukkur44.512.0No. sig. changeBelow Low1166.6EH (1986)369.5"
            "INDUSKotri17.90.3No. sig. changeBelow Low980.3EH (1956)184.1"
            "CHENABPunjnad8.40.0No sig. changeBelow Low802.5EH (1973)146.6"
            "Spatial: Isolated</body></html>")
        obs = {o.station_name: o for o in PMDScraper().parse_flood_bulletin(html)}
        expected = {
            "Kalabagh (Indus)": (50600, 44700),
            "Chashma Barrage": (58400, 51200),
            "Taunsa Barrage": (70200, 54400),
            "Guddu Barrage": (56500, 49100),
            "Sukkur Barrage": (44500, 12000),
            "Kotri Barrage": (17900, 300),
            "Panjnad": (8400, 0),
        }
        for name, (inflow, outflow) in expected.items():
            with self.subTest(station=name):
                self.assertIn(name, obs)
                self.assertAlmostEqual(obs[name].inflow_cusecs, inflow)
                self.assertAlmostEqual(obs[name].outflow_cusecs, outflow)
                self.assertEqual(obs[name].forecast_range, "No sig. change")
                self.assertEqual(obs[name].observed_at, date(2026, 10, 15))
        self.assertIn("Tarbela Reservoir", obs)


# Column text as pdfplumber crop produces it (left column, form feed, right).
# Values: 24-Dec-2026 report from the live audit where known.
IRSA_COLUMN_TEXT = """INDUS RIVER SYS
Daily Wa
24.12
INDUS @ TARBELA
LEVEL = 1500.00
DEAD LEVEL = 1402.00
MEAN INFLOW = 30000 Cs
MEAN OUTFLOW = 28000 Cs
KALABAGH:
U/S DISCHARGE = 26700 Cs
D/S DISCHARGE = 21700 Cs
Thal = 1000 Cs
TAUNSA:
U/S DISCHARGE = 20000 Cs
D/S DISCHARGE = 18000 Cs
SUKKUR:
U/S DISCHARGE = 20160 Cs
D/S DISCHARGE = 2500 Cs
* Canal W/dls = 17660 Cs
JHELUM @ MANGLA:
LEVEL = 1150.00
DEAD LEVEL = 1050.00
MEAN INFLOW = 5000 Cs
MEAN OUTFLOW = 9000 Cs
PANJNAD
U/S DISCHARGE = 8000 Cs
D/S DISCHARGE = 1000 Cs
\f
STEM AUTHORITY
ater Situation
2026
KABUL @ NOWSHERA
MEAN DISCHARGE = 12200 Cs
CHASHMA:
LEVEL = 641.70
DEAD LEVEL = 638.15
MEAN INFLOW = 27892 Cs
MEAN OUTFLOW = 26000 Cs
C-J Link = 1000 Cs
GUDDU:
U/S DISCHARGE = 19000 Cs
D/S DISCHARGE = 17000 Cs
KOTRI:
U/S DISCHARGE = 6845 Cs
D/S DISCHARGE = 0 Cs
Canal W/dls = 6845 Cs
CHENAB @ MARALA:
MEAN U/S DISCHARGE = 9000 Cs
MEAN D/S DISCHARGE = 7000 Cs
"""

IRSA_FULL_TEXT = """INDUS RIVER SYSTEM AUTHORITY
Daily Water Situation
24.12.2026
INDUS @ TARBELA KABUL @ NOWSHERA
LEVEL = 1500.00 MEAN DISCHARGE = 12200 Cs
CHASHMA:
KALABAGH: LEVEL = 641.70
U/S DISCHARGE = 26700 Cs DEAD LEVEL = 638.15
D/S DISCHARGE = 21700 Cs MEAN INFLOW = 27892 Cs
KOTRI:
SUKKUR: U/S DISCHARGE = 6845 Cs
U/S DISCHARGE = 20160 Cs D/S DISCHARGE = 0 Cs
D/S DISCHARGE = 2500 Cs Canal W/dls = 6845 Cs
CHENAB @ MARALA:
JHELUM @ MANGLA: MEAN U/S DISCHARGE = 9000 Cs
PANJNAD
U/S DISCHARGE = 8000 Cs
D/S DISCHARGE = 1000 Cs
"""


class TestIRSATruth(unittest.TestCase):
    def setUp(self):
        self.obs = IRSAParser().parse_text(
            IRSA_FULL_TEXT, IRSA_COLUMN_TEXT, "http://example/Data24-12-2026.pdf",
            date(2026, 12, 24))
        self.by_name = {o.asset_name: o for o in self.obs}

    def test_all_11_stations(self):
        for name in ("Tarbela Reservoir", "Kabul @ Nowshera", "Mangla Reservoir",
                     "Chenab @ Marala", "Kalabagh (Indus)", "Chashma Barrage",
                     "Taunsa Barrage", "Guddu Barrage", "Sukkur Barrage",
                     "Kotri Barrage", "Panjnad"):
            self.assertIn(name, self.by_name)

    def test_sukkur_kotri_not_swapped(self):
        self.assertEqual(self.by_name["Sukkur Barrage"].upstream_discharge_cusecs, 20160)
        self.assertEqual(self.by_name["Sukkur Barrage"].downstream_discharge_cusecs, 2500)
        self.assertEqual(self.by_name["Kotri Barrage"].upstream_discharge_cusecs, 6845)
        self.assertEqual(self.by_name["Kotri Barrage"].downstream_discharge_cusecs, 0)

    def test_kalabagh_chashma_not_cross_assigned(self):
        kalabagh = self.by_name["Kalabagh (Indus)"]
        self.assertEqual(kalabagh.upstream_discharge_cusecs, 26700)
        self.assertEqual(kalabagh.downstream_discharge_cusecs, 21700)
        self.assertIsNone(kalabagh.water_level_ft)
        chashma = self.by_name["Chashma Barrage"]
        self.assertEqual(chashma.water_level_ft, 641.7)
        self.assertEqual(chashma.inflow_cusecs, 27892)
        self.assertEqual(chashma.outflow_cusecs, 26000)
        self.assertIsNone(chashma.upstream_discharge_cusecs)

    def test_kabul_discharge(self):
        self.assertEqual(self.by_name["Kabul @ Nowshera"].discharge_cusecs, 12200)

    def test_printed_date_verification(self):
        self.assertEqual(parse_printed_date(IRSA_FULL_TEXT), date(2026, 12, 24))
        with self.assertRaises(ValueError):
            IRSAParser().parse_text(IRSA_FULL_TEXT, IRSA_COLUMN_TEXT, "",
                                    date(2026, 12, 25))
        with self.assertRaises(ValueError):
            IRSAParser().parse_text("no date here", IRSA_COLUMN_TEXT, "",
                                    date(2026, 12, 24))


class TestIRSAIngestMapping(unittest.TestCase):
    def test_observed_at_is_0600_pkt_in_utc(self):
        ts = bulletin_observed_at(date(2026, 12, 24))
        self.assertEqual(ts.tzinfo, timezone.utc)
        self.assertEqual((ts.year, ts.month, ts.day, ts.hour), (2026, 12, 24, 1))

    def test_kabul_row_surfaces_discharge_in_inflow_outflow(self):
        obs = IRSAObservation(asset_name="Kabul @ Nowshera",
                              asset_type="river_station",
                              observed_at=date(2026, 12, 24),
                              discharge_cusecs=12200)
        row = _obs_to_row(obs, asset_id=9, source_id=1, raw_record_id=1)
        self.assertEqual(row["inflow_cusecs"], 12200)
        self.assertEqual(row["outflow_cusecs"], 12200)
        self.assertEqual(row["discharge_cusecs"], 12200)
        self.assertEqual(row["observed_at"].hour, 1)


if __name__ == "__main__":
    unittest.main()
