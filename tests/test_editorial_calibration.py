"""editorial_calibration — deterministic soft multipliers."""

from editorial_calibration import apply_editorial_calibration_batch


def test_calibration_deterministic_same_inputs():
    ev = {
        "type": "MARKET_SHOCK",
        "score": 100.0,
        "market": "Test",
        "_poly_native": {
            "move_type": "repricing",
            "move_quality": "high",
            "cascade_flag": False,
            "time_to_resolution_band": "far",
        },
        "decision_log": {"duplicate_penalty": 0.95, "coverage_bucket": "politics"},
        "volume24h": 200_000.0,
    }
    archive = []
    js1 = {}
    js2 = {}
    apply_editorial_calibration_batch([ev], js1, archive)
    s1 = ev["score"]
    ev2 = {
        "type": "MARKET_SHOCK",
        "score": 100.0,
        "market": "Test",
        "_poly_native": {
            "move_type": "repricing",
            "move_quality": "high",
            "cascade_flag": False,
            "time_to_resolution_band": "far",
        },
        "decision_log": {"duplicate_penalty": 0.95, "coverage_bucket": "politics"},
        "volume24h": 200_000.0,
    }
    apply_editorial_calibration_batch([ev2], js2, archive)
    assert abs(s1 - ev2["score"]) < 1e-6
    assert "editorial_calibration" in ev2
    assert "_calibration_score_multiplier" in ev2


def test_calibration_bounded_multiplier():
    ev = {"type": "WHALE_ALERT", "score": 50.0, "market": "X", "_poly_native": {}}
    apply_editorial_calibration_batch([ev], {}, [])
    m = ev.get("_calibration_score_multiplier", 1.0)
    assert 0.9 <= m <= 1.11
