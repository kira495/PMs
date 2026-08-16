"""Fair-probability chain: microprice -> devig -> fee-adj -> carry-adj.

Every stage is callable separately and the full step dict is returned so the chain is
auditable end-to-end (the whole product position is "we use fair probs, not raw prices").

Formulas chosen for being simple + defensible, documented below. Tweak in place when
real-data Phase 1 reveals (a) microprice needs full-ladder depth weighting or
(b) carry curve needs per-venue discounting.

microprice:
    Depth-weighted fair cross between best bid and best ask.
        microprice = (ask_size * bid + bid_size * ask) / (bid_size + ask_size)
    Fallback to mid when sizes unknown: microprice = (bid + ask) / 2.
    All prices expressed in {0..1} probability units; venues giving prices in cents
    should be divided by 100 before calling.

devig:
    Normalize a multi-outcome price vector so probabilities sum to 1.
        devig_p_i = raw_p_i / sum(raw_p_j)
    For binary markets pass (yes_p, no_p) where no_p = 1 - mid for symmetric vigorish.
    Output is the headline yes probability in [0,1] and the full vector for forensics.

fee_adj:
    Half-round-trip fee, mapped symmetrically so the adjustment points to the centre:
        fee_adj_p = (microprice - f/2) / (1 - f)
    Where `f` is the round-trip fee fraction (maker+taker where applicable). With no
    fee f=0 reduces to identity. At f=0.04 and microprice 0.90 -> fee_adj = 0.8854,
    i.e. extreme yes is pulled inward; the longer-dated, the more this matters.

carry_adj:
    Stablecoin-discount the headline. A token paying 1 at expiry has PV exp(-y*t),
    so today's risk-neutral implied probability is price / exp(-y*t) = price * exp(y*t).
        carry_adj_p = clip(fee_adj_p * exp(y * t_years), max=0.9999)
    For 90c one-year market at 5% yield -> 0.946. Clipped < 1 so spreads are visible.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC


@dataclass
class FairProbChain:
    """Result of running the chain on a single market snapshot."""

    microprice: float
    devig_p: float
    fee_adj_p: float
    carry_adj_p: float
    fair_prob: float
    steps: dict = field(default_factory=dict)


def microprice(bid: float | None, ask: float | None,
               bid_size: float | None = None, ask_size: float | None = None) -> float:
    if bid is None or ask is None:
        raise ValueError("microprice needs both bid and ask")
    if bid > ask:
        bid, ask = ask, bid  # defensive
    if ask_size and bid_size and (ask_size + bid_size) > 0:
        return (ask_size * bid + bid_size * ask) / (ask_size + bid_size)
    return (bid + ask) / 2.0


def devig(prices: Sequence[float]) -> list[float]:
    s = sum(prices)
    if s <= 0:
        raise ValueError(f"devig: sum of prices must be > 0, got {s}")
    return [p / s for p in prices]


def fee_adj(p: float, fee_round_trip: float) -> float:
    """Symmetric half-fee adjustment toward the centre.

    Inverts the round-trip fee implied in the observed mid so that `p` equals the
    long-horizon expected frequency in the venue's microstructure if you were
    indifferent to posting either side.
    """
    if not 0.0 <= fee_round_trip < 1.0:
        raise ValueError(f"fee_adj: fee must be in [0,1), got {fee_round_trip}")
    f = fee_round_trip
    if fee_round_trip == 0:
        return p
    return (p - f / 2.0) / (1.0 - f)


def carry_adj(p: float, yield_annual: float, t_years: float, clip_max: float = 0.9999) -> float:
    """Stablecoin-discount the headline fair prob.

    `yield_annual`: annualized risk-free-ish stablecoin yield (e.g. 0.05 for 5%).
    `t_years`: time to expiry in years.
    """
    if t_years < 0:
        raise ValueError("carry_adj: t_years must be >= 0")
    out = p * math.exp(yield_annual * t_years)
    return min(out, clip_max)


def compute_chain(
    bid: float | None,
    ask: float | None,
    *,
    bid_size: float | None = None,
    ask_size: float | None = None,
    no_price: float | None = None,                 # for binary devig; defaults to 1 - mid
    fee_round_trip: float = 0.0,
    yield_annual: float = 0.0,
    t_years: float = 0.0,
) -> FairProbChain:
    mic = microprice(bid, ask, bid_size, ask_size)
    no_p = no_price if no_price is not None else (1.0 - mic)
    dev = devig([mic, no_p])[0]
    fee = fee_adj(dev, fee_round_trip)
    carry = carry_adj(fee, yield_annual, t_years)
    return FairProbChain(
        microprice=mic,
        devig_p=dev,
        fee_adj_p=fee,
        carry_adj_p=carry,
        fair_prob=carry,
        steps={
            "bid": bid, "ask": ask, "bid_size": bid_size, "ask_size": ask_size,
            "no_price": no_p, "fee_round_trip": fee_round_trip,
            "yield_annual": yield_annual, "t_years": t_years,
        },
    )


# misc -----------------------------------------------------------------------
def years_between(start_iso: str, end_iso: str) -> float:
    """UTC seconds -> fraction of a year (365.25d). Used by callers with expiry strings."""
    from datetime import datetime
    a = datetime.fromisoformat(start_iso.replace("Z", "+00:00")).astimezone(UTC)
    b = datetime.fromisoformat(end_iso.replace("Z", "+00:00")).astimezone(UTC)
    return max(0.0, (b - a).total_seconds() / (365.25 * 24 * 3600))