"""Phase-1 demo notebook (runnable as a script).

Loads the latest Polymarket summarize CSV produced by `ingest.oneshot.poly_markets`,
runs the fair-prob chain on every market with both a best_bid and best_ask, optionally
carry-adjusts markets with > 30d to expiry at a default 5% stablecoin yield, and dumps:
  - data/processed/poly_fair_probs_<ts>.csv     per-market chain output
  - data/processed/poly_divergence_candidates_<ts>.csv  top-N by residual -0.5 distance,
                                                          as the eyeball table for hand-matching
  - docs/figures/poly_fair_prob_hist_<ts>.png    histogram of fair probs

Run:   .venv/bin python notebooks/01_pricing_v0.py

This is the v0 notebook from the plan (days 6-10). Real Phase 1 workloads this against
the *hand-matched* clusters across all three venues; this script only exercises the
chain on Polymarket public data + a per-venue eyeball table. Cross-venue divergences
start once the matching CSV (data/matched/template.csv) is populated by hand.

Unit-test sanity lives in pricing/fair_prob.py (-h-style prints); this script does
NOT re-assert the chain math, only the pipeline glue against real data.
"""
from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")  # headless on the Mac Mini
import matplotlib.pyplot as plt

from common import PROCESSED_DIR, RAW_DIR, ROOT, get_logger
from pricing.fair_prob import compute_chain, years_between

log = get_logger("notebooks.01_pricing_v0")
FIG_DIR = ROOT / "docs" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_YIELD = 0.05      # Phase-1 placeholder; swap for a real curve later
CARRY_ABOVE_DAYS = 30     # only apply carry to markets longer than 30d to expiry


def _latest_csv(prefix: str) -> Path | None:
    files = sorted(RAW_DIR.glob(f"{prefix}*.csv"))
    return files[-1] if files else None


def _to_float(x: Any) -> float | None:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _expiry_years(row: dict) -> float:
    end = row.get("expiry")
    if not end:
        return 0.0
    try:
        now = datetime.now(UTC).isoformat()
        return years_between(now, end)
    except Exception:
        return 0.0


def run() -> None:
    csv_path = _latest_csv("poly_markets_summary")
    if csv_path is None:
        log.error("no poly summary CSV under data/raw/. dropping.")
        return
    log.info("loading %s", csv_path)
    with csv_path.open() as f:
        rows = list(csv.DictReader(f))
    log.info("rows: %d", len(rows))

    out_rows = []
    for r in rows:
        bb, ba = _to_float(r.get("best_bid")), _to_float(r.get("best_ask"))
        # Polymarket best_bid / best_ask expressed in {0..1} probability units (yes side).
        if bb is None or ba is None:
            continue
        if not (0.0 < bb <= ba < 1.0001):
            continue
        n_outcomes = int(_to_float(r.get("n_outcomes")) or 0) or 1
        t_years = _expiry_years(r)
        yield_annual = DEFAULT_YIELD if t_years * 365.25 > CARRY_ABOVE_DAYS else 0.0
        try:
            c = compute_chain(
                bb, ba, fee_round_trip=0.0, yield_annual=yield_annual, t_years=t_years
            )
        except ValueError:
            continue
        out_rows.append({
            "venue": "polymarket",
            "external_id": r.get("external_id"),
            "question": r.get("question"),
            "expiry": r.get("expiry"),
            "n_outcomes": n_outcomes,
            "best_bid": bb,
            "best_ask": ba,
            "microprice": round(c.microprice, 5),
            "devig_p": round(c.devig_p, 5),
            "fee_adj_p": round(c.fee_adj_p, 5),
            "yield_annual": yield_annual,
            "carry_adj_p": round(c.carry_adj_p, 5),
            "fair_prob": round(c.fair_prob, 5),
        })

    if not out_rows:
        log.error("no rows survived the chain. inspect the CSV columns.")
        return
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_csv = PROCESSED_DIR / f"poly_fair_probs_{ts}.csv"
    with out_csv.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    log.info("wrote %d fair-prob rows to %s", len(out_rows), out_csv)

    fig = plt.figure(figsize=(7, 4))
    plt.hist([r["fair_prob"] for r in out_rows], bins=50, color="#5ad2a0", edgecolor="#0d1b1e")
    plt.xlabel("fair_prob")
    plt.ylabel("# markets")
    plt.title("Polymarket fair-prob distribution")
    fig.tight_layout()
    fig_path = FIG_DIR / f"poly_fair_prob_hist_{ts}.png"
    fig.savefig(fig_path, dpi=110)
    log.info("hist written to %s", fig_path)

    # divergence candidate table: markets whose prob is decisively != 0.5 AND have volume,
    # sorted to surface the ones most likely to cross-list on Kalshi/HL during hand-matching.
    def _vol(r) -> float:
        return _to_float(r.get("volume")) or 0.0

    rich = [r for r in rows if _vol(r) > 50_000]
    rich_rows = []
    for r in rich:
        bb, ba = _to_float(r.get("best_bid")), _to_float(r.get("best_ask"))
        if bb is None or ba is None or not (0.0 < bb <= ba < 1.0001):
            continue
        c = compute_chain(bb, ba)
        rich_rows.append({
            "external_id": r.get("external_id"),
            "question": (r.get("question") or "")[:140],
            "expiry": r.get("expiry"),
            "best_bid": bb, "best_ask": ba,
            "fair_prob": round(c.fair_prob, 4),
            "volume": _vol(r),
            "n_outcomes": int(_to_float(r.get("n_outcomes")) or 0) or 1,
        })
    rich_rows.sort(key=lambda x: -x["volume"])
    div_csv = PROCESSED_DIR / f"poly_divergence_candidates_{ts}.csv"
    with div_csv.open("w", newline="") as f:
        if rich_rows:
            w = csv.DictWriter(f, fieldnames=list(rich_rows[0].keys()))
            w.writeheader()
            w.writerows(rich_rows[:60])
        log.info("wrote %d divergence-candidate rows to %s", len(rich_rows[:60]), div_csv)

    # console eyeball table
    print("\nTop 12 Polymarket markets by volume (fair_prob chain sanity, v0):")
    print(f"{'vol':>12}  {'fair':>6}  {'bid':>5}  {'ask':>5}  question")
    for r in rich_rows[:12]:
        print(
            f"{int(r['volume']):>12}  {r['fair_prob']:>6.3f}"
            f"  {r['best_bid']:>5.3f}  {r['best_ask']:>5.3f}  {r['question']}"
        )


if __name__ == "__main__":
    run()