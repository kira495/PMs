# Terms of Service — Redistribution Constraints

**Status: half-confirmed from public docs. Verbatim commercial-redistribution clauses for
Kalshi and Polymarket still need to be pasted in (both sites rate-limited the fetch — try
from a residential IP next). Re-check before the first paid contract.**

## Kalshi (kalshi.com)
- Account + API key for trade execution; the **public markets endpoint is readable
  without a key** (verified: `GET /trade-api/v2/markets` returns 80k rows unauthenticated).
- The Kalshi API docs reference a "Developer Agreement"
  (linked from https://docs.kalshi.com/) — by using the API you're bound to it.
- **Check:** redistribution/derivatives clause in the Developer Agreement. Open question
  for legal review: does "no commercial redistribution" extend to derived fair probabilities
  computed from their books? Compare to weather/exchange-data models (derived vs raw).
- Mitigation if restrictive: paid tier offers only Polymarket+HIP-4 raw plus Kalshi-derived
  metrics (computed server-side, not redisplayed).
- KYC/region: Kalshi is CFTC-regulated DPHM, US-only clients — relevant to clientele
  segmentation, not data ToS.

Verbatim clause(s):
> _(TODO: paste from https://kalshi.com/developer-agreement once rate-limit clears)_

## Polymarket (gamma-api.polymarket.com, clob.polymarket.com)
- CLOB API + Gamma API + onchain (Polygon). Verified public, no key required.
- `gamma-api.polymarket.com/markets` returns 2100 active rows, paginated by 100s,
  paginating deeper than offset 2000 returns 422 — use `/markets/keyset`.
- **Check:** ToS on commercial reuse of public market data + rules text. Onchain data
  is public (Polygon); rules text is operator-published.

Verbatim clause(s):
> _(TODO: paste from https://polymarket.com/terms — confirm exact URL)_ 

## Hyperliquid (api.hyperliquid.xyz /info)
- `/info` endpoint is fully public, no key. Verified endpoints (see `ingest/oneshot/hl_markets.py`):
  - `{"type":"meta"}`                    — perp universe (232 entries on mainnet).
  - `{"type":"metaAndAssetCtxs"}`        — joined perp universe + asset context.
  - `{"type":"outcomeMeta"}`            — HIP-4 questions + outcomes (the prediction markets;
                                            12 outcomes across 2 questions on this pull).
  - `{"type":"l2Book","coin":"#<enc>"}`  — HIP-4 l2 book. encoding = 10*outcome_id + side.
- HIP-4 fees currently zero for early testing (per docs) — affects our fee_adj stage: set
  `fee_round_trip=0` for HIP-4 markets.
- HIP-4 binary "recurring outcome" market settles daily at 06:00 UTC against HyperCore
  mark price (verified live book: "No change" Yes side bid 0.81 / ask 0.8102 with depth).
- **Check:** docs don't explicitly state reuse rights for outcomeMeta / l2Book data.
  Reasoning-by-analogy: on-validator market data is public like any L1 market; analytics
  on it should be safe. Confirm with legal before the API monetizes raw redirect.

Verbatim clause(s):
> _(TODO: confirm from https://hyperliquid.gitbook.io/hyperliquid-docs/ — no explicit
> redistribution clause visible in info-endpoint / HIP-4 docs as of this writing)_

## UMA oracle
- Polygon contract events (disputes, votes) are public onchain data — safe to reference.
- Post-mortem posts should describe outcome, not reproduce private dispute text.

## Legal posture
- Publish as research/analytics. No trade execution, no custody, no advice language.
- Standard disclaimer on every artifact: "Not investment advice. Probabilities are model
  estimates, not market quotes."

## Decision log
- 2026-07-21: confirmed public-readable Kalshi markets endpoint (no key needed for listings).
- 2026-07-21: confirmed Polymarket Gamma is keyless, public, paginated.
- 2026-07-21: confirmed Hyperliquid HIP-4 endpoints — `outcomeMeta` + `l2Book` with the
  `#<10*outcome+side>` coin convention. Fees currently zero on HIP-4 (Phase-1 fee_adj=0).
- TODO: re-attempt verbatim ToS pulls from a residential IP; paste Kalshi Developer Agreement
  + Polymarket ToS once available.