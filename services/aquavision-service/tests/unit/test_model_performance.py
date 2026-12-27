from ml.prediction_api import _feature_importance


def test_feature_importance_accepts_both_stored_shapes():
    assert _feature_importance({"a": 0.5, "b": float("nan"), "c": float("inf")}) == {"a": 0.5}
    assert _feature_importance([["a", 0.5], ["b", 0.1]]) == {"a": 0.5, "b": 0.1}
    assert _feature_importance(["a", "bcd"]) == {} and _feature_importance(None) == {}
