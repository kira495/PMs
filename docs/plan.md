# Build Plan

See the operator's master plan (pasted into the project at init). Summary of phases:

- **Phase 0 (days 1-3):** name, repo, infra, ToS read, data access checklist
- **Phase 1 (days 3-14):** manual hand-match of 40-60 events, de-biasing stack v0 in notebook, launch report
- **Phase 2 (weeks 3-6):** ingestion (event-sourced), matching engine (embeddings + Claude rules-diff), divergence bot live
- **Phase 3 (weeks 7-12):** Discrepancy Board, Resolution Risk Ratings, Calibration Leaderboard, UMA Watch
- **Phase 4 (months 4-6):** API (x402 per-call) + fund feed subscription

## First 72 hours (literal task list)
1. Name + register handle/domain; set up repo on the Mac Mini
2. Read Kalshi + Polymarket API ToS; note redistribution constraints in `docs/tos.md`
3. Three one-shot scripts: pull full market lists from Kalshi, Polymarket (Gamma), Hyperliquid `/info`
4. Start the hand-matching CSV — first 20 clusters, biggest events first, full rules text captured
5. Notebook: microprice + de-vig on those 20; eyeball the first real divergence table
6. Draft the launch report outline; screenshot the ugliest divergence — tweet #1 material

## Kill / pivot criteria
- Week 8: if divergences are persistently tiny/noise-dominated (thesis wrong) → pivot to resolution-risk ratings + calibration research.
- If Kalshi ToS blocks commercial redistribution: restrict paid tier to Polymarket+HIP-4 raw + Kalshi-derived metrics.

## Success checkpoints
- Day 14: launch report live, >=50k impressions, >=10 inbound DMs
- Week 6: bot live, >=1 post/day sustained, screenshot by account >50k
- Week 12: dashboard MAU >=1,000; leaderboard cited by >=1 journalist
- Month 6: >=3 paying API/feed customers OR >=$3k MRR OR acqui-hire conversation in flight