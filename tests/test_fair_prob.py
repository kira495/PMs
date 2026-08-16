from math import isclose

import pytest

from pricing.fair_prob import (
    carry_adj,
    compute_chain,
    devig,
    fee_adj,
    microprice,
    years_between,
)


def test_microprice_weighted():
    # BMP formula: weights each price by the OPPOSITE side's size, so a deep bid
    # pulls microprice toward the ask (large bid = buyers intense = price drifting up).
    assert isclose(microprice(0.80, 0.90, bid_size=10, ask_size=1), 0.8909, abs_tol=1e-4)


def test_microprice_mid_fallback():
    assert isclose(microprice(0.88, 0.92), 0.90)


def test_devig_normalizes():
    out = devig([0.6, 0.45])
    assert isclose(sum(out), 1.0)
    assert isclose(out[0], 0.5714, abs_tol=1e-4)


def test_fee_adj_identity():
    assert isclose(fee_adj(0.9, 0.0), 0.9)


def test_fee_adj_extreme_pulled_inward():
    assert isclose(fee_adj(0.9, 0.04), 0.9167, abs_tol=1e-4)


def test_carry_adj_long_dated_high_price():
    # 90c market, 5% yield, 1y -> 0.9461
    assert isclose(carry_adj(0.9, 0.05, 1.0), 0.9461, abs_tol=1e-4)


def test_carry_clip_below_one():
    assert carry_adj(0.99, 0.30, 2.0) < 1.0


def test_chain_no_adjustments():
    c = compute_chain(0.88, 0.92)
    assert isclose(c.fair_prob, 0.9)
    assert isclose(c.microprice, 0.9)


def test_chain_full_stack_long_dated():
    c = compute_chain(0.89, 0.91, fee_round_trip=0.04, yield_annual=0.05, t_years=1.0)
    # mic=0.9, devig=0.9, fee_adj=(0.9-0.02)/0.96=0.91666..., carry=0.91666*exp(0.05)=0.9637
    assert isclose(c.fair_prob, 0.9637, abs_tol=1e-4)


def test_years_between_past_expires_clipped():
    assert years_between("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z") == pytest.approx(
        1 / 365.25, rel=1e-6
    )
    assert years_between("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z") == 0.0


def test_fee_bounds_check():
    with pytest.raises(ValueError):
        fee_adj(0.5, 1.5)