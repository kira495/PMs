"""Divergence engine: rank cross-venue fair-prob gaps + apply bot filters.

Inputs:
  - Pending matches (Exact/Near grade) — `data/matched/pending_*.json` from the engine.
  - Latest fair-prob snapshot per market — `data/processed/poll_*.json` from the poller.

Output:
  - Per-tick divergence set: `data/processed/divergences_<ts>.json`.
  - Per-cluster running persistence state: `data/processed/divergence_state.json` (a
    small counter file that survives across ticks, recording how many consecutive
    ticks each cluster's spread has been "live" and ≥ threshold).

Bot filters (anti-cry-wolf):
  - residual_spread >= MIN_SPREAD (start at 0.04 / 4pts).
  - executable_size >= MIN_EXECUTABLE_USD (start at $25k).
  - cluster.grade in {Exact, Near}.
  - persistence >= PERSISTENCE_TICKS (start at 3 ticks).
  - daily post cap (start at 5/day) — enforced by the bot driver, not here.

Until the matching engine grades more clusters Exact, output will be dominated by Near.
That's intended — the operator's daily review queue converts Near → Exact or rejects.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from common import MATCHED_DIR, PROCESSED_DIR, get_logger

log = get_logger("match.divergence")

MIN_SPREAD = 0.04           # 4 percentage points
MIN_EXECUTABLE_USD = 25_000
PERSISTENCE_TICKS = 3
DAILY_POST_CAP = 5
STATE_FILE = PROCESSED_DIR / "divergence_state.json"


# +
@dataclass
class Divergence:
    cluster_id: str                # synthetic key (venue_a, venue_b, ext_id_a, ext_id_b)
    venue_a: str
    venue_b: str
    external_id_a: str
    external_id_b: str
    question_a: str
    question_b: str
    fair_prob_a: float
    fair_prob_b: float
    residual_spread: float
    executable_size_usd: float
    attribution_tag: str           # liquidity / rules_mismatch / resolution_premium / clientele
    grade: str                     # Exact | Near | Correlated — bot won't post Correlated
    persistence: int
    snap_at: str


@dataclass
class DivergenceState:
    spread_history: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    persistence: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    last_seen_at: dict[str, str] = field(default_factory=dict)


def _load_pending() -> list[dict]:
    files = sorted(MATCHED_DIR.glob("pending_*.json"))
    if not files:
        return []
    return json.loads(files[-1].read_text())


def _load_poll() -> list[dict]:
    files = sorted(PROCESSED_DIR.glob("poll_*.json"))
    if not files:
        return []
    return json.loads(files[-1].read_text())


def _poll_indexed(poll: list[dict]) -> dict[tuple[str, str], dict]:
    return {(r["venue"], str(r["external_id"])): r for r in poll}


def _attribution(d: Divergence) -> str:
    """Heuristic attribution tag for the bot's post copy.

    See `docs/attribution.md` for the rubric — kept crude for now; hand-review will
    catch mislabels during the manual-approve phase.
    """
    # tiny executable size + wide spread → liquidity gap
    if d.executable_size_usd < 1_500 and d.residual_spread > 0.07:
        return "liquidity"
    # large executable size + narrow spread → clientele segmentation (both venues
    # have depth but they're priced differently)
    if d.executable_size_usd > 50_000 and d.residual_spread < 0.05:
        return "clientele"
    # graded Near with timing/strike diffs in the pending pair → rules_mismatch
    # (we can't see the diffs here so default rules_mismatch to Below-MIN without
    # better signal — the operator will upgrade to resolution_premium by hand)
    if d.grade == "Near":
        return "rules_mismatch"
    return "unclassified"


def detect_divergences(pending: list[dict] | None = None,
                       poll: list[dict] | None = None,
                       state: DivergenceState | None = None,
                       ) -> tuple[list[Divergence], DivergenceState]:
    """Return (above-threshold divergences with persistence, updated_state).

    Markets not currently above threshold reset their persistence counter to 0.
    """
    pending = pending if pending is not None else _load_pending()
    poll = poll if poll is not None else _load_poll()
    state = state or _load_state()

    pidx = _poll_indexed(poll)
    snap_at = (poll[0]["snap_at"] if poll else
               datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))

    cluster_keys_seen: set[str] = set()
    out: list[Divergence] = []

    for p in pending:
        if p["grade"] not in ("Exact", "Near"):
            continue
        ka = (p["query_venue"], p["query_external_id"])
        kb = (p["target_venue"], str(p["target_external_id"]))
        ra = pidx.get(ka)
        rb = pidx.get(kb)
        if ra is None or rb is None:
            continue
        fa = ra.get("fair_prob")
        fb = rb.get("fair_prob")
        if fa is None or fb is None:
            continue
        spread = abs(fa - fb)
        # executable cross size = the cheapest venue's bid depth + the pricier venue's
        # ask depth, capped at the spread-available inside. Phase-1 plain proxy: the
        # minimum of (bid_depth cheaper-side + ask_depth pricier-side) and (vice versa).
        # Switch to a true cross-venue book merge in Phase 3.
        a_bid = float(ra.get("depth_bid_dollars") or 0)
        a_ask = float(ra.get("depth_ask_dollars") or 0)
        b_bid = float(rb.get("depth_bid_dollars") or 0)
        b_ask = float(rb.get("depth_ask_dollars") or 0)
        if fa < fb:
            # buy A (bid), sell B (ask) — executable size = min(a_bid, b_ask)
            exec_usd_quoted = min(a_bid, b_ask)
        else:
            exec_usd_quoted = min(b_bid, a_ask)
        cluster_key = (
            f"{p['query_venue']}:{p['query_external_id']}"
            f"|{p['target_venue']}:{p['target_external_id']}"
        )
        cluster_keys_seen.add(cluster_key)

        if spread >= MIN_SPREAD:
            state.persistence[cluster_key] += 1
        else:
            state.persistence[cluster_key] = 0
        state.spread_history[cluster_key].append(spread)
        state.spread_history[cluster_key] = state.spread_history[cluster_key][-32:]
        state.last_seen_at[cluster_key] = snap_at

        if spread < MIN_SPREAD:
            continue
        if exec_usd_quoted < MIN_EXECUTABLE_USD:
            # tracking-only update; do not emit
            continue
        if state.persistence[cluster_key] < PERSISTENCE_TICKS:
            continue

        d = Divergence(
            cluster_id=cluster_key,
            venue_a=p["query_venue"], venue_b=p["target_venue"],
            external_id_a=p["query_external_id"], external_id_b=p["target_external_id"],
            question_a=p["query_question"], question_b=p["target_question"],
            fair_prob_a=fa, fair_prob_b=fb,
            residual_spread=round(spread, 4),
            executable_size_usd=round(exec_usd_quoted, 2),
            attribution_tag="unclassified",
            grade=p["grade"],
            persistence=state.persistence[cluster_key],
            snap_at=snap_at,
        )
        d.attribution_tag = _attribution(d)
        out.append(d)

    # persist state — keys no longer present in pending reset to 0
    for k in list(state.persistence):
        if k not in cluster_keys_seen:
            state.persistence[k] = 0

    out.sort(key=lambda x: (-x.residual_spread * x.executable_size_usd))
    return out, state


def _load_state() -> DivergenceState:
    s = DivergenceState()
    if STATE_FILE.exists():
        try:
            raw = json.loads(STATE_FILE.read_text())
            items = {k: list(v) for k, v in raw.get("spread_history", {}).items()}
            s.spread_history = defaultdict(list, items)
        except Exception as e:
            log.warning("state file corrupt (%s); starting fresh", e)
    return s


def save_state(state: DivergenceState) -> Path:
    payload = {
        "spread_history": {k: v for k, v in state.spread_history.items() if v},
        "persistence": dict(state.persistence),
        "last_seen_at": dict(state.last_seen_at),
    }
    STATE_FILE.write_text(json.dumps(payload, default=str, indent=2))
    return STATE_FILE


def write_divergences(divs: list[Divergence]) -> Path:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = PROCESSED_DIR / f"divergences_{ts}.json"
    out.write_text(json.dumps([asdict(d) for d in divs], default=str, indent=2))
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true",
                   help="don't write state or divergence files, print only")
    args = p.parse_args()
    divs, state = detect_divergences()
    print(f"\n{len(divs)} above-threshold divergences (after persistence filter)")
    for d in divs[:10]:
        print(f"  {d.attribution_tag:18} {d.grade:6} spread={d.residual_spread:.4f}"
              f"  size=${d.executable_size_usd:,.0f}  persist={d.persistence}/{PERSISTENCE_TICKS}")
        print(f"    {d.venue_a}:{d.external_id_a}  = {d.fair_prob_a:.4f}")
        print(f"    {d.venue_b}:{d.external_id_b}  = {d.fair_prob_b:.4f}")
        print(f"    {d.question_a[:70]}")
        print(f"    {d.question_b[:70]}")
    if not args.dry_run:
        save_state(state)
        written = write_divergences(divs)
        log.info("wrote %d divergences -> %s", len(divs), written)


if __name__ == "__main__":
    main()