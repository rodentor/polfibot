"""publish_text_contract — sistem sözleşmesi birim testleri."""
import pytest

import config as cfg
from publish_text_contract import (
    apply_publish_text_contract,
    apply_system_repairs,
    evaluate_integrity_warnings,
    normalize_unicode_dashes,
)


def test_normalize_unicode_dashes():
    assert normalize_unicode_dashes("A — B") == "A - B"
    assert normalize_unicode_dashes("Hook – Title") == "Hook - Title"
    assert "—" not in normalize_unicode_dashes("x — y — z")


def test_repair_still_rather_than():
    raw = "The contract is still rather than locking in."
    out, applied = apply_system_repairs(raw)
    assert "adjusting rather than" in out
    assert "orphan_still_rather_than" in applied
    assert not evaluate_integrity_warnings(out)


def test_contract_disabled_returns_skipped():
    prev = cfg.PUBLISH_TEXT_CONTRACT_ENABLED
    cfg.PUBLISH_TEXT_CONTRACT_ENABLED = False
    try:
        t, meta = apply_publish_text_contract("hello", None, mode="main")
        assert t == "hello"
        assert meta.get("skipped") is True
    finally:
        cfg.PUBLISH_TEXT_CONTRACT_ENABLED = prev


def test_contract_attaches_meta_to_event():
    ev: dict = {}
    t, meta = apply_publish_text_contract(
        "Still rather than done.", ev, mode="reply"
    )
    assert "_publish_text_contract_reply" in ev
    assert ev["_publish_text_contract_reply"]["mode"] == "reply"
    assert "repairs_applied" in meta
