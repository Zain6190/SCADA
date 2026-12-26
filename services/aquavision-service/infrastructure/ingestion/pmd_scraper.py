# infrastructure/ingestion/pmd_scraper.py
# Scrape PMD/FFD (Flood Forecasting Division) river gauge + flood data.
# Source: https://ffd.pmd.gov.pk/bulletin/bulletin
# Includes retry logic for transient HTTP errors.
import re
import hashlib
import logging
import io
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional, Dict

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

logger = logging.getLogger(__name__)

PMD_BASE = "https://ffd.pmd.gov.pk"
PMD_BULLETIN_URL = f"{PMD_BASE}/bulletin/bulletin"


@dataclass
class PMDObservation:
    station_name: str
    river: str
    observed_at: date
    # The bulletin table has NO gauge level column: Inflow/Outflow are in
    # THOUSANDS of cusecs. gauge_level_ft stays None unless a future
    # bulletin format actually prints a gauge reading.
    gauge_level_ft: Optional[float] = None
    inflow_cusecs: Optional[float] = None
    outflow_cusecs: Optional[float] = None
    discharge_cusecs: Optional[float] = None  # = inflow, cusecs
    flood_status: str = "NORMAL"
    forecast_trend: str = "STEADY"
    forecast_range: str = ""
    historical_max: Optional[float] = None
    source_url: str = ""
    raw_text: str = ""


# Station definitions: (search_key, river, canonical_name)
STATIONS = [
    ("Tarbela", "INDUS", "Tarbela Reservoir"),
    ("Kalabagh", "INDUS", "Kalabagh (Indus)"),
    ("Chashma", "INDUS", "Chashma Barrage"),
    ("Taunsa", "INDUS", "Taunsa Barrage"),
    ("Guddu", "INDUS", "Guddu Barrage"),
    ("Sukkur", "INDUS", "Sukkur Barrage"),
    ("Kotri", "INDUS", "Kotri Barrage"),
    ("Nowshera", "KABUL", "Kabul @ Nowshera"),
    ("Mangla", "JHELUM", "Mangla Reservoir"),
    ("Rasul", "JHELUM", "Rasul"),
    ("Marala", "CHENAB", "Chenab @ Marala"),
    ("Khanki", "CHENAB", "Khanki"),
    ("Qadirabad", "CHENAB", "Qadirabad"),
    ("Trimmu", "CHENAB", "Trimmu"),
    # Bulletin spells it "Punjnad"; canonical asset name is "Panjnad".
    ("Punjnad", "CHENAB", "Panjnad"),
    ("Panjnad", "CHENAB", "Panjnad"),
    ("Jassar", "RAVI", "Jassar"),
    ("Shahdara", "RAVI", "Shahdara"),
    ("Balloki", "RAVI", "Balloki"),
    ("Sidhnai", "RAVI", "Sidhnai"),
    ("G.S. Wala", "SUTLEJ", "G.S. Wala"),
    ("Sulemanki", "SUTLEJ", "Sulemanki"),
    ("Islam", "SUTLEJ", "Islam"),
]

# Longest/most-severe first: regex alternation is ordered, so "Very High"
# must be tried before the inner "High" or severity is silently downgraded.
STATUS_PATTERN = (
    r'(Exceptionally High|Very High|Below Low|Medium|High|Low)'
)


PKT = timezone(timedelta(hours=5), name="PKT")


@dataclass
class BulletinMeta:
    bulletin_date: date
    issued_at: Optional[datetime] = None      # tz-aware, PKT
    observation_time: Optional[time] = None   # e.g. 06:00 PST as printed


def parse_bulletin_metadata(text: str) -> BulletinMeta:
    """Parse the bulletin date/issued time printed on the page.

    The page header reads e.g. "DAILY FLOOD BULLETIN 15-OCT-2026
    Issued: 15 Oct 2026, 11:00 ... Actual Observations at 0600 PST".
    Raises ValueError when no bulletin date can be found - callers must
    fail honestly instead of stamping today's date on old data (the
    fake-freshness bug: Oct bulletin re-stored daily as new).
    """
    bulletin_date = None
    m = re.search(r"DAILY FLOOD BULLETIN\s+(\d{1,2})-([A-Za-z]{3,9})-(\d{4})", text)
    if m:
        for fmt in ("%d-%b-%Y", "%d-%B-%Y"):
            try:
                bulletin_date = datetime.strptime(
                    f"{m.group(1)}-{m.group(2).title()}-{m.group(3)}", fmt).date()
                break
            except ValueError:
                continue
    issued_at = None
    im = re.search(
        r"Issued:?\s*(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})(?:,?\s*(\d{1,2}):(\d{2}))?",
        text)
    if im:
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                d = datetime.strptime(
                    f"{im.group(1)} {im.group(2).title()} {im.group(3)}", fmt).date()
                hh = int(im.group(4) or 0); mm = int(im.group(5) or 0)
                issued_at = datetime(d.year, d.month, d.day, hh, mm, tzinfo=PKT)
                if bulletin_date is None:
                    bulletin_date = d
                break
            except ValueError:
                continue
    if bulletin_date is None:
        raise ValueError(
            "FFD bulletin date not found on page; refusing to stamp today's date")
    obs_time = None
    om = re.search(r"Observations?\s+at\s+(\d{3,4})\s*PST", text)
    if om:
        raw = om.group(1).zfill(4)
        obs_time = time(int(raw[:2]), int(raw[2:]))
    return BulletinMeta(bulletin_date=bulletin_date, issued_at=issued_at,
                        observation_time=obs_time)


# The same bulletin prints both "No sig. change" and "No. sig. change".
_NO_CHANGE = r"No\.?\s*sig\.?\s*change"
# Rising/falling forecasts, printed when the river is changing fast:
# "140 F 80" (falling to 80), "100 R150 F 80" (rising to 150, then falling).
_NUM = r"\d+(?:\.\d+)?"
_RISE_FALL = rf"{_NUM}(?:\s*[RF]\s*{_NUM})+"
_FORECAST_RE = re.compile(
    rf"^({_NO_CHANGE}|{_NUM}\s*-\s*{_NUM}|{_RISE_FALL})$", re.IGNORECASE)
# Inflow/outflow are printed with exactly one decimal, in thousands of
# cusecs, concatenated: "46.072.5" = 46.0 + 72.5, "1150.01100.0" =
# 1150.0 + 1100.0. Try every split where both sides match \d+\.\d and
# the remainder is a valid forecast; prefer the split whose forecast
# parses, which disambiguates >=1000 values.
_FLOW_RE = re.compile(r"^(\d+\.\d)(\d+\.\d)(.*)$")


def split_inflow_outflow_forecast(before_status: str):
    """Return (inflow_k, outflow_k, forecast_range) or (None, None, raw)."""
    s = before_status.strip()
    m = _FLOW_RE.match(s)
    if not m:
        return None, None, s
    # _FLOW_RE is greedy on the first group; also try shorter first groups
    # by scanning split positions, validating the forecast remainder.
    candidates = []
    for i in range(3, len(s)):
        left, rest = s[:i], s[i:]
        if not re.fullmatch(r"\d+\.\d", left):
            continue
        m2 = re.match(r"^(\d+\.\d)(.*)$", rest)
        if not m2:
            continue
        forecast = m2.group(2).strip()
        if _FORECAST_RE.match(forecast):
            candidates.append((float(left), float(m2.group(1)), forecast))
    if not candidates:
        return None, None, s
    # The true split is the one where forecast range is sane; when several
    # parse (rare), the longest inflow (greedy) matches print layout.
    inflow, outflow, forecast = candidates[-1]
    if re.fullmatch(_NO_CHANGE, forecast, re.IGNORECASE):
        forecast = "No sig. change"
    elif re.fullmatch(_RISE_FALL, forecast, re.IGNORECASE):
        forecast = re.sub(r"\s*([RF])\s*", r" \1 ", forecast.upper())
    else:
        forecast = re.sub(r"\s*-\s*", " - ", forecast)
    return inflow, outflow, forecast



class PMDScraper:
    """Scrape FFD Lahore flood bulletins and discharge reports."""

    def __init__(self):
        self.client = httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers={"User-Agent": "IBCP-SCADA/1.0 (water-data-ingestion)"},
        )

    def fetch_bulletin_page(self, attempts: int = 3, wait_seconds: float = 60.0) -> str:
        """Fetch the main FFD bulletin page with retry logic.

        The scheduler path keeps the long 1/2/4-minute backoff; interactive
        callers (the dashboard ingest button) pass attempts=1 or a short wait
        so a transient network error cannot hang the request for minutes.
        """
        @retry(
            stop=stop_after_attempt(attempts),
            wait=wait_exponential(multiplier=wait_seconds, min=wait_seconds, max=15 * wait_seconds),
            retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.ConnectError, httpx.TimeoutException)),
            before_sleep=before_sleep_log(logger, logging.WARNING),
        )
        def _fetch_with_retry() -> str:
            resp = self.client.get(PMD_BULLETIN_URL)
            resp.raise_for_status()
            return resp.text

        return _fetch_with_retry()

    def parse_flood_bulletin(self, html: str, target_date: date = None) -> List[PMDObservation]:
        """Parse river discharge data from the FFD flood bulletin.

        observed_at is the BULLETIN date printed on the page, never
        date.today(). If target_date is given it is an expectation: a
        mismatch raises ValueError so a stale bulletin cannot be stored
        under a requested date. Unparseable bulletin date also raises.
        """
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text()
        meta = parse_bulletin_metadata(text)
        if target_date is not None and target_date != meta.bulletin_date:
            raise ValueError(
                f"FFD bulletin is dated {meta.bulletin_date}, not requested "
                f"{target_date}; refusing to store under the wrong date")
        bulletin_date = meta.bulletin_date

        observations = []
        obs_match = re.search(r'Observations?\s+at\s+\d+', text)
        if not obs_match:
            logger.warning("No 'Observations at' section found in FFD bulletin")
            return observations
        start = obs_match.start()
        end_match = re.search(r'Spatial:|Intensity|Note:', text[start+100:])
        obs_text = text[start:start+100+end_match.start()] if end_match else text[start:start+5000]

        seen_canonical = set()
        for search_key, river, canonical_name in STATIONS:
            if canonical_name in seen_canonical:
                continue
            idx = obs_text.find(search_key)
            if idx < 0:
                continue
            after_station = obs_text[idx + len(search_key):]
            status_match = re.search(STATUS_PATTERN, after_station)
            if not status_match:
                logger.debug(f"No status found for {search_key}")
                continue
            before_status = after_station[:status_match.start()]
            status = status_match.group(1)
            after_status = after_station[status_match.end():]

            inflow_k, outflow_k, forecast_range = split_inflow_outflow_forecast(before_status)
            if inflow_k is None:
                logger.warning(f"Unparseable flow numbers for {search_key}: {before_status!r}")
                continue

            historical = None
            hist_match = re.match(r'([\d.]+)', after_status)
            if hist_match:
                try:
                    historical = float(hist_match.group(1))
                except ValueError:
                    pass

            obs = PMDObservation(
                station_name=canonical_name,
                river=river.title(),
                observed_at=bulletin_date,
                gauge_level_ft=None,  # bulletin prints no gauge level
                inflow_cusecs=inflow_k * 1000,
                outflow_cusecs=outflow_k * 1000,
                discharge_cusecs=inflow_k * 1000,
                flood_status=self._normalize_flood_status(status),
                forecast_trend="STEADY",
                forecast_range=forecast_range,
                historical_max=historical,
                raw_text=after_station[:100],
            )
            observations.append(obs)
            seen_canonical.add(canonical_name)
            logger.info(f"Parsed: {canonical_name} - inflow={inflow_k}K, outflow={outflow_k}K, status={status}")

        logger.info(f"Parsed {len(observations)} observations from FFD bulletin {bulletin_date}")
        return observations

    def _normalize_flood_status(self, raw: str) -> str:
        raw_upper = raw.upper().strip()
        if "EXCEPTIONALLY" in raw_upper:
            return "EXCEPTIONALLY_HIGH"
        elif "VERY" in raw_upper and "HIGH" in raw_upper:
            return "VERY_HIGH"
        elif raw_upper.startswith("BELOW LOW") or raw_upper == "BELOW LOW":
            return "BELOW_LOW"
        elif "MEDIUM" in raw_upper:
            return "MEDIUM"
        elif "HIGH" in raw_upper:
            return "HIGH"
        elif "LOW" in raw_upper:
            return "LOW"
        elif "NO SIG" in raw_upper:
            return "NORMAL"
        return "NORMAL"

    def close(self):
        self.client.close()


def scrape_pmd_today() -> List[PMDObservation]:
    """Convenience: scrape today's FFD data."""
    scraper = PMDScraper()
    try:
        html = scraper.fetch_bulletin_page()
        return scraper.parse_flood_bulletin(html)
    finally:
        scraper.close()


if __name__ == "__main__":
    import sys
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    logging.basicConfig(level=logging.INFO)

    scraper = PMDScraper()
    try:
        html = scraper.fetch_bulletin_page()
        obs = scraper.parse_flood_bulletin(html)
        print(f"\nParsed {len(obs)} observations:")
        for o in obs:
            print(f"  {o.station_name} ({o.river}) {o.observed_at}: inflow={o.inflow_cusecs}, outflow={o.outflow_cusecs} cusecs, status={o.flood_status}, forecast={o.forecast_range}")
    finally:
        scraper.close()
