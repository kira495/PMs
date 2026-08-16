"""Top-level matching engine.

Pipeline per query market:
  1. Embed the query market's question+rules and pull top-k candidates from each
     target venue's index.
  2. For each candidate, run the rules_diff stage → RulesDiff with proposed_grade.
  3. Keep only candidates graded Exact/Near (drop Correlated).
  4. Emit a `PendingMatch` record for the review UI / CSV output.

Output:
  - `data/matched/pending_<ts>.json` — list of {cluster_id_candidates, grade, diff}
  - Console summary: per-venue counts of Exact/Near/Correlated.

For Phase 1 the engine runs in dry-run mode: read input from `data/raw/*.json`
(produced by the one-shot ingesters), produce candidates, run the rules-diff,
and write the review queue. No DB writes (those happen in the daily review UI —
the user is the human-in-the-loop for grading).
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from common import MATCHED_DIR, RAW_DIR, get_logger
from match.candidates import index_venue, query
from match.rules_diff import RulesDiff, diff_markets

log = get_logger("match.engine")


@dataclass
class PendingMatch:
    query_venue: str
    query_external_id: str
    target_venue: str
    target_external_id: str
    grade: str                       # Exact | Near | Correlated
    diffs: dict[str, str]
    explanation: str
    encoder: str
    similarity: float
    query_question: str
    target_question: str
    query_expiry: str | None
    target_expiry: str | None
    rules_text_a: str
    rules_text_b: str
    pairs_args: dict = field(default_factory=dict)


def load_markets_for_venue(venue: str) -> list[dict]:
    """Pull the latest one-shot dump from data/raw/ for a venue."""
    venues_map = {
        "polymarket": "poly_markets.json",
        "kalshi": "kalshi_markets.json",
        "hyperliquid": "hl_markets.json",
    }
    name = venues_map.get(venue)
    if name is None:
        log.error("unknown venue: %s", venue)
        return []
    stem = name.rsplit(".", 1)[0]
    files = sorted(RAW_DIR.glob(f"{stem}*.json"))
    if not files:
        log.warning("no raw dump for venue=%s; run ingest.oneshot.%s first.", venue, venue)
        return []
    with files[-1].open() as f:
        rows = json.load(f)
    # normalize to the shared schema (the one-shot scripts already do this)
    for r in rows:
        r.setdefault("venue", venue)
    return rows


def build_indexes(venues: list[str]) -> dict[str, int]:
    n = {}
    for v in venues:
        rows = load_markets_for_venue(v)
        # filter out markets without rules text + without at least a question (so the
        # fallback embedding isn't all zeros). Kept loose so the wide Kalshi universe
        # still gets most rows.
        rows = [r for r in rows if (r.get("question") or "") or (r.get("rules_text") or "")]
        n[v] = index_venue(v, rows)
        log.info("indexed %s: %d markets", v, n[v])
    return n


def match_all(venues: list[str], *, k: int = 10,
              expiry_window_days: float = 14.0) -> list[PendingMatch]:
    """For every market in each venue, find candidates in every OTHER venue.

    Symmetric dedup: if (poly_42, kalshi_X) is found, we don't also emit (kalshi_X, poly_42)
    separately — we emit one PendingMatch per unordered cross-venue pair.
    """
    build_indexes(venues)
    pending: list[PendingMatch] = []
    seen_pairs: set[tuple[str, str]] = set()

    by_venue: dict[str, list[dict]] = {v: load_markets_for_venue(v) for v in venues}
    sorted_venues = sorted(venues)

    for qi, qa_venue in enumerate(sorted_venues):
        for qb_venue in sorted_venues[qi + 1:]:
            for m in by_venue[qa_venue]:
                cands = query(m, qb_venue, k=k, expiry_window_days=expiry_window_days)
                for cand, sim in cands:
                    key = tuple(sorted([
                        f"{qa_venue}:{m.get('external_id')}",
                        f"{qb_venue}:{cand.get('external_id')}",
                    ]))
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    rd = diff_markets(m, cand)
                    pending.append(_to_pending(m, cand, rd, sim, qa_venue, qb_venue))

    return pending


def _to_pending(a: dict, b: dict, rd: RulesDiff, sim: float,
                qa_venue: str, qb_venue: str) -> PendingMatch:
    return PendingMatch(
        query_venue=qa_venue,
        query_external_id=str(a.get("external_id")),
        target_venue=qb_venue,
        target_external_id=str(b.get("external_id")),
        grade=rd.proposed_grade,
        diffs=dict(rd.differences),
        explanation=rd.explanation,
        encoder=rd.encoder,
        similarity=round(sim, 4),
        query_question=(a.get("question") or "")[:300],
        target_question=(b.get("question") or "")[:300],
        query_expiry=a.get("expiry"),
        target_expiry=b.get("expiry"),
        rules_text_a=a.get("rules_text") or "",
        rules_text_b=b.get("rules_text") or "",
    )


def write(pending: list[PendingMatch]) -> Path:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = MATCHED_DIR / f"pending_{ts}.json"
    with out.open("w") as f:
        json.dump([asdict(p) for p in pending], f, default=str, indent=2)
    exact = [p for p in pending if p.grade == "Exact"]
    near = [p for p in pending if p.grade == "Near"]
    corr = [p for p in pending if p.grade == "Correlated"]
    log.info("wrote %d pending matches -> %s", len(pending), out)
    log.info("grades  Exact=%d  Near=%d  Correlated=%d", len(exact), len(near), len(corr))
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="Cross-venue matching engine")
    p.add_argument("--venues", default="polymarket,hyperliquid",
                   help="comma-separated set of venues to match across")
    p.add_argument("--k", type=int, default=10,
                   help="candidate depth per venue (before rules-diff)")
    p.add_argument("--expiry-window-days", type=float, default=14.0,
                   help="filter candidates outside this expiry delta (pass 0 to disable)")
    args = p.parse_args()
    venues = [v.strip() for v in args.venues.split(",") if v.strip()]
    window = args.expiry_window_days if args.expiry_window_days > 0 else None
    pending = match_all(venues, k=args.k, expiry_window_days=window or 14.0)
    write(pending)


if __name__ == "__main__":
    main()