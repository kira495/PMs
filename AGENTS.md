# AGENTS.md — operating notes for AI agents working on this repo

## Project
The Probability Layer: fair-value engine for event probabilities across Kalshi,
Polymarket, and Hyperliquid HIP-4. See `docs/plan.md` for the full build plan and
`docs/tos.md` for venue-data redistribution constraints.

## Environment
- Python 3.14 venv at `.venv/`. Heavy deps (anthropic, qdrant, fastapi) declared in
  `pyproject.toml` but **not** installed by default — only `httpx`, `tenacity`,
  `python-dotenv`, `pydantic`, `pytest`, `matplotlib` are pulled so the ingesters
  and pricing tests run headlessly. Add what you need with `.venv/bin/pip install`.
- Modules are imported by project root, so prepend `PYTHONPATH=/home/rahul/PMs`:

```
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m ingest.oneshot.poly_markets
```

## Commands you should run after edits
- Lint: `PYTHONPATH=/home/rahul/PMs .venv/bin/ruff check .` (install ruff into .venv first)
- Typecheck: not wired (no mypy yet); ad-hoc via `.venv/bin/python -c "import ..."` is enough
- Tests: `PYTHONPATH=/home/rahul/PMs .venv/bin/python -m pytest tests/ -q`
- Run ingesters: `PYTHONPATH=/home/rahul/PMs .venv/bin/python -m ingest.oneshot.{poly,kalshi,hl}_markets`
- Run a poll tick: `PYTHONPATH=/home/rahul/PMs .venv/bin/python -m ingest.poll --venues polymarket,hyperliquid`
  (Pass `--ticks N --interval-sec T` for N polls with T-second spacing; without a DB it dumps
  to `data/processed/poll_<ts>.json`. With Postgres reachable via `$DATABASE_URL` and
  psycopg installed, the same tick also writes `market_snapshots` + `fair_probs` rows.)
- Pricing notebook: `PYTHONPATH=/home/rahul/PMs .venv/bin/python notebooks/01_pricing_v0.py`
- Review UI: `PYTHONPATH=/home/rahul/PMs .venv/bin/uvicorn dash.review:app --reload --port 8787`
  (dark-terminal match-queue review tool: pending / divergences / alerts / approved tabs;
  approvals are append-only to `data/matched/approved.csv`)
- Apply schema: `psql "$DATABASE_URL" -f sql/001_init.sql && psql "$DATABASE_URL" -f sql/002_rules_versioning.sql`
  (TimescaleDB must be installed; if not, comment out `create_hypertable` calls first)

## Conventions
- Append-only event-sourcing for everything financial (`market_snapshots`, `fair_probs`,
  `resolution_events`, `rules_diff_events`). Never mutate a market's `rules_text` in
  place — the trigger promotes a version bump.
- The pricing module (`pricing/fair_prob.py`) is the de-biasing stack. Keep every stage
  callable separately and have the chain return the stepwise dict (the product position
  is "we use fair probs, not raw prices" — auditability is the brand).
- Don't commit secrets. `.env` is gitignored. Kalshi API key is optional for
  `markets` listing pulls.