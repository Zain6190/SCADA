import json

from infrastructure.flood.district_forecast import (
    ForecastRow,
    RegionLite,
    build_district_forecast,
    geometry_from_geojson,
    horizon_from_model_version,
    match_region_by_text,
    severity_for_probability,
)

GEOJSON = json.dumps(
    {
        "type": "MultiPolygon",
        "coordinates": [[[[72.0, 33.0], [73.0, 33.0], [73.0, 34.0], [72.0, 34.0], [72.0, 33.0]]]],
    }
)


def _region(region_id=1, name="Mardan", region_type="district", parent_name="KPK"):
    return RegionLite(
        region_id=region_id,
        name=name,
        region_type=region_type,
        parent_name=parent_name,
        geometry={"type": "Polygon", "coordinates": []},
    )


def test_horizon_from_model_version():
    assert horizon_from_model_version("xgb_1_7d") == 7
    assert horizon_from_model_version("xgb_12_30d") == 30
    assert horizon_from_model_version("xgb_3_14d") == 14
    assert horizon_from_model_version("xgb_1_3d") == 3
    assert horizon_from_model_version("xgb-flood-v1.2-h7") is None
    assert horizon_from_model_version(None) is None
    assert horizon_from_model_version("") is None


def test_severity_buckets():
    assert severity_for_probability(None) is None
    assert severity_for_probability(0.0) == "NONE"
    assert severity_for_probability(0.19) == "NONE"
    assert severity_for_probability(0.2) == "LOW"
    assert severity_for_probability(0.45) == "MODERATE"
    assert severity_for_probability(0.65) == "HIGH"
    assert severity_for_probability(0.85) == "EXTREME"
    assert severity_for_probability(1.0) == "EXTREME"


def test_text_match_prefers_district_then_province():
    regions = [
        _region(region_id=1, name="KPK", region_type="province", parent_name=None),
        _region(region_id=2, name="Mardan", region_type="district", parent_name="KPK"),
        _region(region_id=3, name="Swat", region_type="tehsil", parent_name="KPK"),
    ]
    assert match_region_by_text("Mardan", "KPK", regions) == 2
    assert match_region_by_text("  mardan ", "Nowhere", regions) == 2
    assert match_region_by_text(None, "kpk", regions) == 1
    assert match_region_by_text("Swat", None, regions) == 3
    assert match_region_by_text(None, None, regions) is None
    assert match_region_by_text("Unknown", "Unknown", regions) is None


def test_build_picks_worst_asset_and_counts():
    regions = [_region()]
    forecasts = [
        ForecastRow(1, "xgb_1_7d", 0.10, 0.05),
        ForecastRow(2, "xgb_2_7d", 0.55, 0.70),
        ForecastRow(2, "xgb_2_14d", 0.30, None),
    ]
    payload = build_district_forecast(
        regions=regions,
        asset_region={1: 1, 2: 1},
        asset_names={1: "Tarbela", 2: "Nowshera"},
        forecasts=forecasts,
        generated_at="2026-10-08T00:00:00+00:00",
        meta={"assets_total": 2, "assets_mapped": 2},
    )

    assert payload["type"] == "FeatureCollection"
    assert payload["horizons"] == [7, 14, 30]
    assert payload["meta"]["assets_mapped"] == 2
    assert len(payload["features"]) == 1

    props = payload["features"][0]["properties"]
    assert props["name"] == "Mardan"
    assert props["province"] == "KPK"
    assert props["asset_count"] == 2
    assert props["max_flood_probability"] == 0.55
    assert props["max_flood_severity"] == "MODERATE"
    assert props["alert"] is True

    by_horizon = {h["horizon_days"]: h for h in props["horizons"]}
    assert sorted(by_horizon) == [7, 14]

    h7 = by_horizon[7]
    assert h7["flood_probability"] == 0.55
    assert h7["flood_asset_id"] == 2
    assert h7["flood_asset_name"] == "Nowshera"
    assert h7["highflow_probability"] == 0.70
    assert h7["highflow_severity"] == "HIGH"
    assert h7["highflow_asset_name"] == "Nowshera"
    assert h7["asset_count"] == 2
    assert h7["alert"] is True

    h14 = by_horizon[14]
    assert h14["flood_probability"] == 0.30
    assert h14["highflow_probability"] is None
    assert h14["highflow_severity"] is None
    assert h14["asset_count"] == 1
    assert h14["alert"] is False


def test_build_skips_unserved_horizons_and_unmapped_assets():
    regions = [_region()]
    forecasts = [
        ForecastRow(1, "xgb_1_3d", 0.95, 0.95),
        ForecastRow(2, "xgb_2_7d", None, None),
        ForecastRow(3, "xgb_3_7d", 0.10, None),
    ]
    payload = build_district_forecast(
        regions=regions,
        asset_region={3: 99},
        asset_names={3: "Unmapped"},
        forecasts=forecasts,
        generated_at="2026-10-08T00:00:00+00:00",
    )
    assert payload["features"] == []
    assert "meta" not in payload


def test_build_excludes_regions_without_forecasts():
    regions = [_region(region_id=1), _region(region_id=2, name="Swabi")]
    forecasts = [ForecastRow(1, "xgb_1_7d", 0.05, None)]
    payload = build_district_forecast(
        regions=regions,
        asset_region={1: 1},
        asset_names={1: "Tarbela"},
        forecasts=forecasts,
        generated_at="2026-10-08T00:00:00+00:00",
    )
    assert len(payload["features"]) == 1
    assert payload["features"][0]["properties"]["region_id"] == 1


def test_alert_rules():
    regions = [_region()]
    calm = build_district_forecast(
        regions=regions,
        asset_region={1: 1},
        asset_names={1: "A"},
        forecasts=[ForecastRow(1, "xgb_1_7d", 0.35, 0.55)],
        generated_at="2026-10-08T00:00:00+00:00",
    )
    assert calm["features"][0]["properties"]["alert"] is False

    flood_alert = build_district_forecast(
        regions=regions,
        asset_region={1: 1},
        asset_names={1: "A"},
        forecasts=[ForecastRow(1, "xgb_1_7d", 0.4, None)],
        generated_at="2026-10-08T00:00:00+00:00",
    )
    assert flood_alert["features"][0]["properties"]["alert"] is True

    highflow_alert = build_district_forecast(
        regions=regions,
        asset_region={1: 1},
        asset_names={1: "A"},
        forecasts=[ForecastRow(1, "xgb_1_7d", None, 0.6)],
        generated_at="2026-10-08T00:00:00+00:00",
    )
    assert highflow_alert["features"][0]["properties"]["alert"] is True


def test_province_feature_uses_own_name():
    regions = [_region(region_id=5, name="Punjab", region_type="province", parent_name=None)]
    forecasts = [ForecastRow(1, "xgb_1_7d", 0.05, None)]
    payload = build_district_forecast(
        regions=regions,
        asset_region={1: 5},
        asset_names={1: "Chashma"},
        forecasts=forecasts,
        generated_at="2026-10-08T00:00:00+00:00",
    )
    props = payload["features"][0]["properties"]
    assert props["name"] == "Punjab"
    assert props["province"] == "Punjab"
    assert props["max_flood_severity"] == "NONE"
    assert props["alert"] is False


def test_geometry_from_geojson():
    assert geometry_from_geojson(GEOJSON)["type"] == "MultiPolygon"
    assert geometry_from_geojson({"type": "Point"}) == {"type": "Point"}
    assert geometry_from_geojson(None) is None
    assert geometry_from_geojson("") is None
    assert geometry_from_geojson("not json") is None
