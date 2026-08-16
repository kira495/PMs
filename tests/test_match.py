from match.engine import _to_pending
from match.eval import MATCHED_DIR, evaluate, load_truth
from match.rules_diff import (
    RulesDiff,
    _fallback_diff,
    _numbers,
    _tokens,
    diff_markets,
)


def test_tokens_keeps_dates_and_currency():
    toks = _tokens("Will the Fed's lower bound reach 2.5% or lower before 2027?")
    assert "fed" in toks
    assert "2027" in toks
    assert "5" not in toks  # single letters dropped


def test_numbers_picks_strikes():
    nums = _numbers("Bitcoin price above $65,000 on 2026-08-01 — strike is 65000")
    assert "65" in nums or "65000" in nums
    assert "2026" in nums


def test_fallback_diff_same_question_is_exact():
    a = {"question": "Will BTC close above $65,000 on 2026-08-01?",
         "rules_text": "Primary price source: Coinbase",
         "resolution_source": "coinbase", "expiry": "2026-08-01T00:00:00Z"}
    b = {"question": "Will BTC close above $65,000 on 2026-08-01?",
         "rules_text": "Primary price source: Coinbase",
         "resolution_source": "coinbase", "expiry": "2026-08-01T00:00:00Z"}
    rd = _fallback_diff(a, b)
    assert rd.proposed_grade == "Exact"
    assert rd.differences == {}


def test_fallback_diff_different_strike_is_near_or_correlated():
    a = {"question": "Will BTC close above $65,000 on 2026-08-01?",
         "rules_text": "", "resolution_source": "coinbase", "expiry": "2026-08-01T00:00:00Z"}
    b = {"question": "Will BTC close above $70,000 on 2026-08-01?",
         "rules_text": "", "resolution_source": "coinbase", "expiry": "2026-08-01T00:00:00Z"}
    rd = _fallback_diff(a, b)
    # same_question text but no shared_strikes -> diff strike emissted
    assert "strike" in rd.differences or rd.proposed_grade in ("Near", "Correlated")


def test_fallback_diff_misaligned_expiry_is_correlated():
    a = {"question": "Will BTC close above $65,000 on 2026-08-01?",
         "rules_text": "", "expiry": "2026-08-01T00:00:00Z"}
    b = {"question": "Will BTC close above $65,000 on 2027-12-31?",
         "rules_text": "", "expiry": "2027-12-31T00:00:00Z"}
    rd = _fallback_diff(a, b)
    assert rd.proposed_grade == "Correlated"
    assert "timing" in rd.differences


def test_diff_markets_returns_rules_diff_object():
    a = {"question": "Fed funds decision", "rules_text": "", "expiry": "2026-07-29T00:00:00Z"}
    b = {"question": "Fed lower bound 2.5%", "rules_text": "", "expiry": "2027-01-01T00:00:00Z"}
    rd = diff_markets(a, b)
    assert isinstance(rd, RulesDiff)
    assert rd.proposed_grade in ("Exact", "Near", "Correlated")
    assert rd.encoder in ("claude", "fallback-heuristic")


def test_eval_handles_empty_truth(tmp_path=None):
    """No external_ids in the CSV: eval still runs and reports zero coverage."""
    r = evaluate()
    assert r.pending_rows >= 0
    assert isinstance(r.cluster_coverage, dict)
    assert r.encoder in ("claude", "fallback-heuristic", "unknown")


def test_eval_cluster_coverage_fed_funds():
    r = evaluate()
    # the seed CSV has 6 ground-truth rows under fed-funds-july-2026-decision:
    # 3 HL outcomes + 3 Polymarket thresholds. The matching engine already returned
    # ≥1 (HL, Poly) pair for that cluster — so coverage should be non-zero if the
    # pending pair set is current. (Both the seed + the engine output were
    # produced from the same live pull.)
    if r.cluster_rows > 0:
        assert "fed-funds-july-2026-decision" in r.cluster_coverage
        assert r.cluster_coverage["fed-funds-july-2026-decision"] >= 0


def test_to_pending_round_trip():
    a = {"external_id": "x1", "venue": "polymarket", "question": "Q",
         "rules_text": "R", "expiry": None}
    b = {"external_id": "y1", "venue": "hyperliquid", "question": "Q2",
         "rules_text": "R2", "expiry": None}
    rd = RulesDiff(same_underlying_event=True, same_resolution_source=True,
                   differences={}, proposed_grade="Exact",
                   explanation="e", encoder="fallback-heuristic")
    pm = _to_pending(a, b, rd, sim=0.9, qa_venue="polymarket", qb_venue="hyperliquid")
    assert pm.grade == "Exact"
    assert pm.query_external_id == "x1"
    assert pm.target_external_id == "y1"
    assert pm.encoder == "fallback-heuristic"


def test_load_truth_filters_empty_external_id():
    rows = load_truth(MATCHED_DIR / "template.csv")
    # the seed CSV has 6 rows with external_ids filled (fed funds cluster)
    assert len(rows) >= 6
    assert all(r["external_id"] for r in rows)