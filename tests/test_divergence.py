
import pytest

import match.divergence as div
from match.divergence import (
    PERSISTENCE_TICKS,
    DivergenceState,
    detect_divergences,
)


def _pending(query_venue="polymarket", target_venue="hyperliquid",
             query_external_id="ABC", target_external_id="510",
             query_q="Q poly", target_q="Q hl", grade="Near") -> list[dict]:
    return [{
        "query_venue": query_venue, "query_external_id": query_external_id,
        "target_venue": target_venue, "target_external_id": target_external_id,
        "query_question": query_q, "target_question": target_q,
        "grade": grade,
    }]


def _poll(fair_prob_a=0.7, fair_prob_b=0.85,
          depth_bid_a=30_000, depth_ask_a=30_000,
          depth_bid_b=30_000, depth_ask_b=30_000) -> list[dict]:
    return [
        {
            "venue": "polymarket", "external_id": "ABC",
            "snap_at": "2026-07-21T20:00:00Z",
            "fair_prob": fair_prob_a,
            "depth_bid_dollars": depth_bid_a,
            "depth_ask_dollars": depth_ask_a,
        },
        {
            "venue": "hyperliquid", "external_id": "510",
            "snap_at": "2026-07-21T20:00:00Z",
            "fair_prob": fair_prob_b,
            "depth_bid_dollars": depth_bid_b,
            "depth_ask_dollars": depth_ask_b,
        },
    ]


def test_below_persistence_threshold_not_emitted():
    state = DivergenceState()
    divs, state = detect_divergences(_pending(), _poll(), state)
    assert divs == []
    assert state.persistence["polymarket:ABC|hyperliquid:510"] == 1


def test_persistence_reached_emits_divergence():
    state = DivergenceState()
    # feed 3 ticks in
    for _ in range(PERSISTENCE_TICKS):
        divs, state = detect_divergences(_pending(), _poll(), state)
    assert len(divs) == 1
    assert divs[0].residual_spread == pytest.approx(0.15, abs=1e-3)
    assert divs[0].persistence == PERSISTENCE_TICKS
    assert divs[0].attribution_tag in ("liquidity", "clientele", "rules_mismatch", "unclassified")


def test_spread_below_threshold_resets_persistence():
    state = DivergenceState()
    # 2 near-threshold ticks then 1 below
    divs, state = detect_divergences(_pending(), _poll(), state)  # tick 1
    divs, state = detect_divergences(_pending(), _poll(), state)  # tick 2
    divs, state = detect_divergences(_pending(), _poll(fair_prob_b=0.71), state)  # tick 3 below
    assert divs == []
    assert state.persistence["polymarket:ABC|hyperliquid:510"] == 0


def test_executable_size_below_min_not_emitted_even_when_persistent():
    state = DivergenceState()
    for _ in range(PERSISTENCE_TICKS):
        divs, state = detect_divergences(_pending(), _poll(depth_bid_a=10, depth_ask_a=10,
                                                            depth_bid_b=10, depth_ask_b=10), state)
    assert divs == []


def test_correlated_grade_skipped():
    state = DivergenceState()
    for _ in range(PERSISTENCE_TICKS):
        divs, state = detect_divergences(_pending(grade="Correlated"), _poll(), state)
    assert divs == []


def test_attribution_liquidity_when_tiny_size_and_wide_spread(monkeypatch):
    # lower thresholds for this test so the synthetic small-but-real divergence
    # actually emits. The default MIN_EXECUTABLE_USD is conservative for production.
    monkeypatch.setattr(div, "MIN_EXECUTABLE_USD", 1_000)
    monkeypatch.setattr(div, "MIN_SPREAD", 0.04)
    state = DivergenceState()
    poll = _poll(fair_prob_a=0.5, fair_prob_b=0.95,
                 depth_bid_a=1_499, depth_ask_a=1_499,
                 depth_bid_b=1_499, depth_ask_b=1_499)
    for _ in range(PERSISTENCE_TICKS + 1):
        divs, state = detect_divergences(_pending(), poll, state)
    assert divs, "expected divergence to pass persistence + size filters"
    assert divs[0].attribution_tag == "liquidity"