"""Stabilization phase: policy, enforcement, lineage, staged copy, drift."""

from content_strategy import ContentCategory, StrategyContext

from editorial_copy_staged import run_staged_copy_pipeline
from editorial_drift_control import build_editorial_drift_report, record_publish_for_drift
from editorial_policy import build_editorial_policy_log
from editorial_score_lineage import build_score_lineage
from editorial_strategy_enforcement import enforce_strategy_context


def _base_ctx(cat: ContentCategory) -> StrategyContext:
    from content_strategy import _CATEGORY_SPECS, _STRUCTURE_DIRECTIVES

    spec = _CATEGORY_SPECS[cat]
    st = spec.structures[0]
    return StrategyContext(
        category=cat,
        structure=st,
        time_slot="transatlantic",
        prompt_mode="broad",
        cluster_label=spec.cluster_label,
        category_directive=spec.directive,
        structure_directive=_STRUCTURE_DIRECTIVES[st],
        active_question=spec.broad_prompt,
        constraints=[],
        iterative_followup=spec.iterative_followup,
    )


def test_policy_log_flags_repricing():
    ev = {
        "type": "MARKET_SHOCK",
        "change": 0.02,
        "_poly_native": {"move_type": "repricing", "title_quality": 0.5},
    }
    log = build_editorial_policy_log(ev, {})
    assert "repricing_non_alarm" in log["flags"]


def test_enforcement_cascade_lateral_to_pattern():
    ctx = _base_ctx(ContentCategory.LATERAL_DISCOVERY)
    ev = {"cascade_flag": True, "_poly_native": {"cascade_flag": True}}
    ec = {"narrative": {"stage": "first_mention"}}
    new_ctx, log = enforce_strategy_context(ctx, ev, ec)
    assert log["enforced"] is True
    assert new_ctx.category == ContentCategory.PATTERN_DISCOVERY


def test_score_lineage_has_keys():
    ev = {
        "score": 12.3,
        "decision_log": {"base_score": 10, "final_score": 12.3},
        "tier_routing_log": {"output_pool": "tier_1a"},
        "_poly_native": {},
    }
    sl = build_score_lineage(ev)
    assert sl["base_score"] == 10
    assert sl["tier_effect"] == "priority_pool_a"


def test_staged_copy_pipeline_runs():
    from editorial_copy_contract import EditorialCopyContract

    ev = {"move_type": "news", "_poly_native": {}}
    ec = {"news_tier": {"tier": "TIER_2"}, "narrative": {"stage": "first_mention"}}
    raw = "Line one\n\nLine two."
    out, log = run_staged_copy_pipeline(
        raw,
        ev,
        ec,
        {"move_type": "news", "time_to_resolution_band": "far"},
        {"flags": []},
        EditorialCopyContract(),
        role="main",
    )
    assert out
    assert "stages" in log
    assert "intent" in log


def test_drift_report_bounded():
    js = {}
    for _ in range(5):
        record_publish_for_drift(
            js,
            category="crypto",
            strategy_category="quick_pulse",
            copy_repaired=False,
            bridge=False,
            authority_bucket="crypto_major",
        )
    rep = build_editorial_drift_report(js)
    assert rep["sample_publish_n"] >= 1
