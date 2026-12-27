"""Skill gate: a forecast must beat persistence before the dashboard shows it.

Persistence ("flow in h days = today's flow") is the standard hydrology
baseline. A walk-forward backtest on official IRSA data (Jul-Dec 2026, 588
pairs) showed the upstream-routing forecast losing badly to it on most
barrages - mean MAPE 59/58/45 % vs 18/30/37 % at 3/7/14 days, and 76 % vs
11 % (3-day) on unseen Oct-Dec data - mainly because summing upstream flow
ignores canal withdrawals at the barrages.

For each physics asset and horizon this module replays both methods over the
recent window and picks routing only if its MAPE is lower on enough samples;
otherwise persistence. The winner's backtest also supplies the confidence and
error stats shown in the UI, so confidence describes the method actually
displayed (it previously came from an unrelated XGBoost holdout).

Tarbela, Mangla, Kabul and Chenab have no routing; their rival is the XGBoost
model, alone or averaged with today's flow ("blend"). See `evaluate_model`.
"""
from __future__ import annotations

import json
import logging
import statistics
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# Routed asset -> upstream assets whose flow reaches it.
UPSTREAM_MAP: Dict[int, List[int]] = {
    3: [1, 9],    # Chashma: Tarbela + Kabul
    4: [1, 9],    # Kalabagh: Tarbela + Kabul
    5: [4],       # Taunsa: Kalabagh
    6: [5],       # Guddu: Taunsa
    7: [6],       # Sukkur: Guddu
    8: [7],       # Kotri: Sukkur
    11: [10, 2],  # Panjnad: Chenab + Mangla
}

ROUTING_DAMPENING = {3: 0.6, 7: 0.25, 14: 0.12}
BACKTEST_DAYS = 120
MIN_SAMPLES = 8

METHOD_ROUTING = "physics_routing"
METHOD_PERSISTENCE = "persistence"
METHOD_MODEL = "xgboost"
METHOD_BLEND = "blend"

# Assets whose forecast comes from the XGBoost model.
MODEL_ASSETS = (1, 2, 9, 10)
MODEL_MIN_SAMPLES = 14   # same bar as forecast_ledger.MIN_FOR_VERDICT
MODEL_MIN_GAIN = 0.05    # at least 5 % smaller mean error than persistence
REPLAY_FILE = Path(__file__).resolve().parent / "artifacts" / "gate_replay.json"


def route_projection(upstream_cusecs: float, trend_pct: Optional[float], lead_time: int) -> float:
    """Upstream flow projected with the asset's own dampened daily trend (+/-40 % cap)."""
    if trend_pct is None:
        return upstream_cusecs
    total_change = trend_pct * ROUTING_DAMPENING.get(lead_time, 0.2) * lead_time
    total_change = max(-40.0, min(40.0, total_change))
    return upstream_cusecs * (1 + total_change / 100)


def trend_from_recent(flows_newest_first: Sequence[float]) -> Optional[float]:
    """Average daily % change: last 7 values vs the 7 before (slope fallback)."""
    flows = [float(f) for f in flows_newest_first[:14]]
    if len(flows) < 7:
        return None
    recent = flows[:7]
    prior = flows[7:14] if len(flows) >= 14 else None
    if prior and sum(prior) > 0:
        recent_avg, prior_avg = sum(recent) / 7, sum(prior) / 7
        return ((recent_avg - prior_avg) / prior_avg) * 100 / 7
    n = len(recent)
    x_mean = (n - 1) / 2
    y_mean = statistics.mean(recent)
    den = sum((i - x_mean) ** 2 for i in range(n))
    if den <= 0 or y_mean <= 0:
        return None
    slope = sum((i - x_mean) * (recent[i] - y_mean) for i in range(n)) / den
    return (slope / y_mean) * 100


def _first_positive(*values) -> Optional[float]:
    for v in values:
        if v is not None and float(v) > 0:
            return float(v)
    return None


def _stats(errors: List[tuple], last: Optional[date]) -> Dict:
    """errors: list of (predicted, actual)."""
    n = len(errors)
    if n == 0:
        return {"n": 0}
    ape = [abs(p - a) / a * 100 for p, a in errors]
    return {
        "n": n,
        "mape_pct": round(sum(ape) / n, 1),
        "mae_cusecs": round(sum(abs(p - a) for p, a in errors) / n),
        "bias_cusecs": round(sum(p - a for p, a in errors) / n),
        "last_scored": last.isoformat() if last else None,
    }


def backtest_series(
    target: Dict[date, Dict[str, Optional[float]]],
    upstream: Dict[int, Dict[date, Optional[float]]],
    upstream_ids: Sequence[int],
    horizons: Sequence[int],
    score_from: Optional[date] = None,
) -> Dict[int, Dict[str, Dict]]:
    """Walk-forward backtest on daily series.

    target[day] = {"actual": flow scored against, "trend": flow used for trend}
    upstream[aid][day] = upstream flow fed to routing.
    Only forecasts issued on/after score_from are scored (earlier days still
    feed the trend). Returns {horizon: {"physics_routing": stats, "persistence": stats}}.
    """
    days = sorted(target)
    up_days = {aid: sorted(d for d, v in upstream.get(aid, {}).items() if v) for aid in upstream_ids}
    out: Dict[int, Dict[str, Dict]] = {}
    for h in horizons:
        pairs_r, pairs_p, last = [], [], None
        for d in days:
            if score_from is not None and d < score_from:
                continue
            base = target[d].get("actual")
            t = d + timedelta(days=h)
            act = target.get(t, {}).get("actual")
            if not base or not act:
                continue
            ups = []
            for aid in upstream_ids:
                prior = [x for x in up_days[aid] if x <= d]
                ups.append(upstream[aid][prior[-1]] if prior else None)
            if not ups or any(u is None for u in ups):
                continue
            hist = [target[x]["trend"] for x in reversed(days) if x <= d and target[x].get("trend")]
            pairs_r.append((route_projection(sum(ups), trend_from_recent(hist), h), act))
            pairs_p.append((base, act))
            last = t
        out[h] = {METHOD_ROUTING: _stats(pairs_r, last), METHOD_PERSISTENCE: _stats(pairs_p, last)}
    return out


def choose_method(result: Dict[str, Dict]) -> str:
    """Routing only if it has enough samples and a strictly lower MAPE."""
    r, p = result.get(METHOD_ROUTING, {}), result.get(METHOD_PERSISTENCE, {})
    if r.get("n", 0) >= MIN_SAMPLES and p.get("n", 0) >= MIN_SAMPLES and r["mape_pct"] < p["mape_pct"]:
        return METHOD_ROUTING
    return METHOD_PERSISTENCE


# ── DB-backed evaluation, cached per asset per day ────────────────────────
_cache: Dict[tuple, Dict] = {}
_lock = threading.Lock()


def evaluate(session, asset_id: int, horizons: Sequence[int] = (3, 7, 14)) -> Dict[int, Dict]:
    """{horizon: {"method": chosen, "stats": chosen backtest, "candidates": both}}.

    Empty dict for non-routed assets or when the data cannot be read.
    """
    if asset_id not in UPSTREAM_MAP or session is None:
        return {}
    key = (asset_id, tuple(horizons), date.today())
    with _lock:
        if key in _cache:
            return _cache[key]

    from sqlalchemy import text as sql_text

    from infrastructure.thresholds.engine import official_observation_sql

    ups = UPSTREAM_MAP[asset_id]
    ids = [asset_id, *ups]
    since = date.today() - timedelta(days=BACKTEST_DAYS + 30)
    try:
        rows = session.execute(
            sql_text(f"""
                SELECT asset_id, (observed_at AT TIME ZONE 'UTC')::date AS d,
                       discharge_cusecs, inflow_cusecs, outflow_cusecs
                FROM aquavision.water_observations
                WHERE asset_id = ANY(:ids) AND observed_at >= :since
                  AND {official_observation_sql()}
                ORDER BY observed_at
            """),
            {"ids": ids, "since": since},
        ).mappings().all()
    except Exception as exc:
        logger.warning("skill gate: observations unavailable for asset %s: %s", asset_id, exc)
        try:
            session.rollback()
        except Exception:
            pass
        return {}

    target: Dict[date, Dict[str, Optional[float]]] = {}
    upstream: Dict[int, Dict[date, Optional[float]]] = {aid: {} for aid in ups}
    for r in rows:  # later rows of the same day overwrite earlier ones
        dis, inf, outf = r["discharge_cusecs"], r["inflow_cusecs"], r["outflow_cusecs"]
        if r["asset_id"] == asset_id:
            target[r["d"]] = {
                "actual": _first_positive(dis, inf, outf),   # flow_baseline default order
                "trend": _first_positive(dis, outf, inf),    # _get_discharge_trend order
            }
        if r["asset_id"] in upstream:
            upstream[r["asset_id"]][r["d"]] = _first_positive(dis, inf)  # routing input

    window_start = date.today() - timedelta(days=BACKTEST_DAYS)
    bt = backtest_series(target, upstream, ups, horizons, score_from=window_start)
    result: Dict[int, Dict] = {}
    for h, cand in bt.items():
        method = choose_method(cand)
        result[h] = {"method": method, "stats": cand[method], "candidates": cand}
    logger.info(
        "skill gate asset %s (window from %s): %s", asset_id, window_start,
        {h: (v["method"], v["stats"].get("mape_pct")) for h, v in result.items()},
    )
    with _lock:
        if len(_cache) > 512:
            _cache.clear()
        _cache[key] = result
    return result


# ── Model assets: XGBoost or blend against persistence ────────────────────

def choose_model_method(pairs: Sequence[tuple]) -> str:
    """pairs: (model, no_change, actual), oldest first.

    The model or the blend must cut the mean error by MODEL_MIN_GAIN and also be
    ahead in both halves of the period, so one flood wave cannot decide it.
    """
    if len(pairs) < MODEL_MIN_SAMPLES:
        return METHOD_PERSISTENCE

    def mae(method, part):
        return sum(abs(blend_value(method, m, b) - a) for m, b, a in part) / len(part)

    half = len(pairs) // 2
    best, best_error = METHOD_PERSISTENCE, mae(METHOD_PERSISTENCE, pairs) * (1 - MODEL_MIN_GAIN)
    for method in (METHOD_BLEND, METHOD_MODEL):
        ahead = all(mae(method, part) < mae(METHOD_PERSISTENCE, part)
                    for part in (pairs[:half], pairs[half:]))
        if ahead and mae(method, pairs) < best_error:
            best, best_error = method, mae(method, pairs)
    return best


def blend_value(method: str, model: float, no_change: float) -> float:
    if method == METHOD_MODEL:
        return model
    return (model + no_change) / 2 if method == METHOD_BLEND else no_change


def _replay_evidence(asset_id: int, horizon: int) -> tuple:
    """(replay date, pairs) for the installed model file, or (None, [])."""
    from ml.forecast_ledger import model_fingerprint

    try:
        data = json.loads(REPLAY_FILE.read_text(encoding="utf-8"))
        entry = data["models"][f"{asset_id}_{horizon}"]
        if entry["model"] != model_fingerprint(asset_id, horizon):
            logger.warning("skill gate: no replay for the installed model %s_%s", asset_id, horizon)
            return None, []
        return date.fromisoformat(data["replayed_on"]), [
            (date.fromisoformat(d), m, b, a) for d, m, b, a in entry["pairs"]]
    except (OSError, KeyError, ValueError) as exc:
        logger.warning("skill gate: replay unreadable for %s_%s: %s", asset_id, horizon, exc)
        return None, []


def evaluate_model(session, asset_id: int, horizons: Sequence[int] = (3, 7, 14)) -> Dict[int, Dict]:
    """Same shape as `evaluate`, plus "evidence": live | replay | none.

    Forecasts really issued by the installed model decide once there are enough
    of them; until then its replay on past official days does. Forecasts of an
    earlier model file never count for or against the installed one.
    """
    if asset_id not in MODEL_ASSETS or session is None:
        return {}
    key = ("model", asset_id, tuple(horizons), date.today())
    with _lock:
        if key in _cache:
            return _cache[key]

    from ml.forecast_ledger import SCORED, verify

    readable = True
    try:
        rows = [r for r in verify(session, "xgboost", asset_id)
                if r["status"] == SCORED and r["baseline"]]
    except Exception as exc:
        logger.warning("skill gate: live scores unavailable for asset %s: %s", asset_id, exc)
        session.rollback()
        rows, readable = [], False

    result: Dict[int, Dict] = {}
    for h in horizons:
        live = sorted((r["issued_on"], r["predicted"], r["baseline"], r["actual"])
                      for r in rows if r["horizon"] == h)
        since, pairs = _replay_evidence(asset_id, h)
        own = [p for p in live if since and p[0] >= since]
        evidence = "replay" if pairs else "none"
        if len(own) >= MODEL_MIN_SAMPLES:
            pairs, evidence = own, "live"
        method = choose_model_method([p[1:] for p in pairs])
        # Without evidence on the model, "no change" can still show its own record.
        scored = pairs or live
        last = scored[-1][0] + timedelta(days=h) if scored else None
        methods = (METHOD_PERSISTENCE, METHOD_BLEND, METHOD_MODEL) if pairs else (METHOD_PERSISTENCE,)
        candidates = {
            m: _stats([(blend_value(m, p, b), a) for _, p, b, a in scored if a > 0], last)
            for m in methods
        }
        result[h] = {"method": method, "stats": candidates[method],
                     "candidates": candidates, "evidence": evidence}
    logger.info("skill gate asset %s: %s", asset_id,
                {h: (v["method"], v["evidence"], v["stats"].get("mae_cusecs")) for h, v in result.items()})
    if readable:
        with _lock:
            _cache[key] = result
    return result


def apply_model_gate(predictions: Dict[int, Dict], gate: Dict[int, Dict], observation: Dict) -> Dict[int, Dict]:
    """Model predictions with the number the gate chose, so everything derived
    from them (trend, stress, flood risk) follows the displayed forecast."""
    from ml.targets import flow_baseline_cusecs

    out = dict(predictions)
    for h, g in gate.items():
        pred = predictions.get(h)
        if not pred or g["method"] == METHOD_MODEL:
            continue
        today = flow_baseline_cusecs(observation, pred.get("target_field"))
        if today <= 0:
            out.pop(h)
            continue
        value = blend_value(g["method"], pred["predicted_cusecs"], today)
        shift = value - pred["predicted_cusecs"]
        lower, upper = pred.get("lower_bound"), pred.get("upper_bound")
        if g["method"] == METHOD_BLEND and lower is not None and upper is not None:
            band = (lower + shift, upper + shift)  # the model's own width
        else:
            factor = 0.10 + 0.02 * h
            band = (value * (1 - factor), value * (1 + factor))
        out[h] = {**pred, "predicted_cusecs": value, "lower_bound": band[0], "upper_bound": band[1],
                  "ci_method": "blend_band" if g["method"] == METHOD_BLEND else "persistence_band"}
    return out
