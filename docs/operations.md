# The Probability Layer — pipeline guide

## End-to-end operational sequence

The system is laid out as discrete stages that share data via the filesystem
(`data/raw/`, `data/matched/`, `data/processed/`). DB persistence is optional — when
Postgres is reachable via `$DATABASE_URL` and `psycopg` is installed, the same
calls that write JSON also append to the appropriate event-sourced tables. From
Phase 2 onward every stage is independently runnable and idempotent.

```
 ingest.oneshot.{poly,kalshi,hl}_markets     # data/raw/<venue>_markets_*.json
        │
        ▼
 ingest.poll --venues polymarket,hyperliquid,kalshi
        │                                     # data/processed/poll_<ts>.json
        │                                     #   (per-snap bid/ask/microprice/fair_prob + stepwise dict)
        ▼
 match.engine --venues polymarket,kalshi,hyperliquid --k 10
        │                                     # data/matched/pending_<ts>.json
        │                                     #   (cross-venue pairs + grade = Exact/Near/Correlated)
        ▼
 match.eval                                 # precision/recall against
        │                                   #   data/matched/template.csv (hand-labeled)
        │                                   # console summary
        ▼
 match.rules_alert --venues ...             # data/processed/rules_diff_<ts>.json
        │                                   #   (the "rules just changed on $X OI market" feed)
        ▼
 match.divergence                           # data/processed/divergences_<ts>.json
                                            #   (above-threshold pairs after persistence filter,
                                            #    with attribution tag + bot-ready payload)
```

## Configuration

All knobs live in three places:

1. **Env** (`~/.env` or `PYTHONPATH=/home/rahul/PMs ./.env`):
   - `KALSHI_API_KEY` — optional, only needed for trade execution (markets listing is public).
   - `VOYAGE_API_KEY` — present → candidate generation uses Voyage voyage-3 1024-d embeddings.
     Absent → fallback deterministic 256-d hash embeddings (works for Phase 1 / cold start).
   - `ANTHROPIC_API_KEY` — present → Claude rules-diff via `claude-3-5-sonnet-latest` with
     structured JSON output. Absent → local heuristic (conservative, near-grade-biased).
   - `QDRANT_URL` — present → cross-venue search persists to Qdrant. Absent → in-memory brute
     force (fine for the ~2k Polymarket / ~80k Kalshi / ~12 HL universe at hand).
   - `DATABASE_URL` — present → ingesters + match.divergence write to Postgres. Absent →
     file-only mode.

2. **Threshold module constants** (so they're import + monkeypatchable from tests):
   - `match/divergence.py`:
     - `MIN_SPREAD = 0.04` (4 percentage points residual).
     - `MIN_EXECUTABLE_USD = 25_000`.
     - `PERSISTENCE_TICKS = 3` consecutive above-threshold snapshots.
     - `DAILY_POST_CAP = 5` (enforced by the bot driver, not the engine).
   - `match/rules_diff.py`: prompt + grading rubric in `SYSTEM_PROMPT`. Tweak in place to
     re-tune precision vs recall — the eval harness tells you immediately whether you
     moved in the right direction.

3. **Seed/eval CSV**: `data/matched/template.csv`. Hand-filled ground truth rows.
   The matching engine + eval harness read this for cluster coverage + grading
   precision/recall. Adding real external_ids moves the harness from "0 truth rows"
   to "real numbers".

## What's wired vs what's stubbed

| Stage              | Status      | Notes                                                              |
|--------------------|-------------|--------------------------------------------------------------------|
| 3 ingesters        | ✅ runnable  | Polymarket 2.1k / Kalshi 80k / Hyperliquid HIP-4 12 outcomes      |
| Pricing chain      | ✅ tested    | 11 tests + 1 v0 notebook against live Polymarket data              |
| DB schema          | ✅ ready     | Timescale + rules-versioning trigger. Apply with `psql -f sql/*.sql` |
| DB writer          | ✅ resilient | psycopg absent → no-op; psycopg present → appended rows           |
| Poller             | ✅ runnable  | `python -m ingest.poll` writes JSON + (optional) DB                |
| Embeddings         | ✅ dual-path | Voyage primary, hash fallback (FALLBACK_DIM=256)                   |
| Candidate gen      | ✅ dual-path | Qdrant primary, in-memory brute force fallback                     |
| Rules-diff         | ✅ dual-path | Claude primary, deterministic heuristic fallback                   |
| Matching engine    | ✅ runnable  | `python -m match.engine` writes pending_<ts>.json                  |
| Eval harness       | ✅ runnable  | `python -m match.eval` prints precision/recall confusion           |
| Rules-diff alert   | ✅ runnable  | `python -m match.rules_alert` diffs latest two raw dumps           |
| Divergence engine  | ✅ runnable  | `python -m match.divergence` writes divergences_<ts>.json          |
| Bot post driver    | 🚧 pending  | logic-only; needs X/Telegram posting client + daily post cap        |
| Review UI          | 🚧 pending  | dead-simple internal page — Next.js or FastAPI single-file app     |
| Dashboard (Phase 3) | 🚧 pending  | Discrepancy Board dark-terminal dashboard                          |
| API (Phase 4)      | 🚧 pending  | FastAPI normalized probability surface + x402 per-call             |

## Tests

```
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m pytest tests/ -q
```

29 tests across:
- `tests/test_fair_prob.py` (11) — microprice, devig, fee_adj, carry_adj, full chain corners
- `tests/test_match.py` (8) — fallback rules-diff heuristic, eval harness, PendingMatch round-trip
- `tests/test_rules_alert.py` (2) — offline diff between consecutive dumps, empty-prior short-circuit
- `tests/test_divergence.py` (8) — persistence filter, attribution tags, executable-size gate

## Day-to-day rhythm (post-week 6 plan)

```
# hourly metadata pull
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m ingest.poll --venues polymarket,hyperliquid

# daily review:
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m match.engine --venues polymarket,hyperliquid --k 10
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m match.eval
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m match.rules_alert --venues polymarket,hyperliquid,kalshi
PYTHONPATH=/home/rahul/PMs .venv/bin/python -m match.divergence
# (~30 min human review of pending_*.json + divergences_*.json)
```

For event days (Fed, FOMC, elections) raise poll cadence via systemd timer override.