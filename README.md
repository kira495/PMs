# The Probability Layer

A fair-value engine for event probabilities across Kalshi, Polymarket, and Hyperliquid HIP-4. Treats cross-venue disagreement as signal — decomposing every divergence into liquidity, fees/carry, and resolution risk.

## Status
Phase 0 — scaffolding. See `docs/plan.md` for the build plan and `docs/tos.md` for redistribution constraints.

## Layout
```
ingest/     one-shot + poller scripts per venue (kalshi, poly, hl)
match/      candidate generation + Claude rules-diff matching engine
pricing/    microprice → devig → fee-adj → carry-adj fair-prob chain
bot/        divergence bot (X/Telegram)
dash/       discrepancy board (Next.js)
api/        FastAPI probability surface + divergence stream
research/   reports, notebooks, leaderboard
sql/        Postgres/Timescale schema + migrations
data/       raw + matched + processed (gitignored)
docs/       plan, ToS notes, methodology
notebooks/  Phase 1 alpha notebooks
```

## Quickstart
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
# one-shot pulls (no keys required for Polymarket / Hyperliquid; Kalshi needs key env)
python -m ingest.oneshot.kalshi_markets
python -m ingest.oneshot.poly_markets
python -m ingest.oneshot.hl_markets
```

## Disclaimer
Published as research/analytics. No trade execution, no custody, no advice.