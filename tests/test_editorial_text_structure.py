"""editorial_text_structure — semantic binary + smart_truncate."""

from editorial_text_structure import (
    build_binary_likelihood_core,
    decompose_binary_will_question,
    extract_resolution_criterion_cues,
    hours_to_resolution,
    merge_news_context_with_cues,
    smart_truncate,
    time_horizon_bucket,
    time_horizon_leading_prefix,
)


def test_decompose_strait_of_hormuz():
    t = "Will the Strait of Hormuz traffic return to normal?"
    d = decompose_binary_will_question(t)
    assert d["ok"] is True
    assert "Strait of Hormuz traffic" in d["inner"]
    assert "returning to normal" in d["inner"]


def test_build_binary_likelihood_core():
    core = build_binary_likelihood_core("Strait of Hormuz traffic returning to normal", 16)
    assert "16%" in core
    assert "likelihood" in core.lower()


def test_smart_truncate_word_boundary():
    s = "Daily transit calls include container, dry bulk, and tanker segments across the region."
    out = smart_truncate(s, 50, ellipsis="…")
    assert len(out) <= 50
    assert not out.endswith(" and…")
    assert "…" in out or len(s) <= 50


def test_smart_truncate_short_unchanged():
    assert smart_truncate("Short text.", 100) == "Short text."


def test_decompose_will_win_bare():
    d = decompose_binary_will_question("Will Candidate X win?")
    assert d["ok"] is True
    assert "winning" in d["inner"].lower() or "win" in d["inner"].lower()


def test_time_horizon_bucket():
    assert time_horizon_bucket(6) == "imminent"
    assert time_horizon_bucket(48) == "short"
    assert time_horizon_bucket(100) == "medium"
    assert time_horizon_bucket(200) == "long"
    assert time_horizon_bucket(2000) == "extended"


def test_time_horizon_prefix_nonempty():
    ev = {"hours_left": 5.0}
    p = time_horizon_leading_prefix(ev, seed=0)
    assert p
    assert "," not in p  # prefix is phrase without comma; comma added in build_binary_likelihood_core


def test_build_binary_likelihood_with_prefix():
    out = build_binary_likelihood_core(
        "X returning to Y", 42, leading_prefix="As resolution draws near"
    )
    assert out.startswith("As resolution draws near,")
    assert "the likelihood" in out.lower()


def test_extract_un_and_merge():
    txt = "This market resolves based on official UN declaration and WHO guidance."
    assert "UN" in str(extract_resolution_criterion_cues(txt))
    merged = merge_news_context_with_cues("First sentence here.", txt, max_total_chars=200)
    assert "Official confirmation" in merged


def test_hours_to_resolution_from_hours_left():
    assert hours_to_resolution({"hours_left": 10.0}) == 10.0
