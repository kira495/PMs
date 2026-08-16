# The Probability Layer — launch report outline (target: days 12–14)

Working title: **"The Same Event Trades at Three Prices"**.

Audience: prediction-market traders, crypto research accounts, prediction-market-adjacent
quants, journalists covering macro/politics. Distribution: long-form on own site /
Substack + 10-tweet thread + direct sends to ~30 relevant accounts.

This outline is the skeleton. The report itself is ~1,500–2,500 words + 3–5 charts.
Every chart is dark-theme, monospace labels, branded corner — every screenshot is an ad.

## Section outline

### 1. The thesis (one page)
The same real-world event — PDF, Fed decision, BTC price level — is listed on Kalshi,
Polymarket, and Hyperliquid HIP-4 at three different "probabilities". Most of the time
the spread is noise. Sometimes it isn't. The launcher question: **what is the
residual disagreement after you stop fooling yourself?**

### 2. Why "yes" means three different things
Three resolution models:
- **Kalshi** — centralized, CFTC-regulated DPHM, US-only clients, internal resolution desk.
- **Polymarket** — UMA optimistic oracle, decentralized dispute window, crypto-native clients.
- **Hyperliquid HIP-4** — validator-deterministic outcome against an onchain oracle feed.
Walk through one headline event (e.g. "BTC > $65k on 2026-08-01") and show how each
venue's rules text actually differs in (a) source, (b) timing window, (c) edge-case
coverage and clarification authority. **This is the section that converts quants.**

### 3. Methodology — the de-biasing stack
Stated plainly enough that quants respect it:
1. **Microprice** — depth-weighted, not last-trade or naive mid.
2. **Devig** — multi-outcome sets normalized to sum to 1.
3. **Fee adjustment** — half-round-trip symmetric, model each venue's effective spread.
4. **Carry adjustment** — stablecoin yield × time-to-expiry (the adjustment that makes
   long-dated 90c markets comparable).
Cycle one example market through every step with the numbers. Mention every adjustment
is stored stepwise in `fair_probs` so it's auditable.

### 4. Top live divergences, ranked
Charts: dark-theme spread history for the top 5–10 by dollar-weighted edge. For each:
attribution tag (liquidity / rules mismatch / resolution premium / clientele) and
dollar-size net of fees. Direct link to the (future) Discrepancy Board.

### 5. The resolution-premium finding (the science)
The flagship hypothesis test: **spread width vs rules-ambiguity score**.
- Ambiguity rubric (named source? enumerated edge cases? clarification authority?
  prior overturn rate) — Claude-scored on a 0–5 scale per market.
- Plot residual spread vs ambiguity across n≈50 hand-matched clusters.
Even a visible positive correlation is publishable and is the empirical hook for
Resolution Risk Ratings in Phase 3.

### 6. UMA dispute post-mortem (the horror story)
Walk through one real UMA-disputed Polymarket market resolution: what triggered the
dispute, what the oracle vote margins were, how Kalshi would have resolved the same
event differently. The point: oracle choice *is* a priced-in risk and the market
sometimes gets it wrong by 30+ cents on a $40M-OI market.

### 7. What's coming
- Wk 5: divergence bot on X.
- Wk 8: live Discrepancy Board.
- Wk 10: Resolution Risk Ratings (letter grade per market).
- Wk 12: Calibration Leaderboard (Brier + log-loss scorecard per venue; quarterly tentpole).
- Months 4–6: normalized probability surface + divergence stream via API (x402 per-call
  for agents, flat-rate keys for humans).

### 8. Disclaimer
Not investment advice. Probabilities are model estimates, not market quotes. No
custody, no execution, no advice. Read `docs/tos.md` for venue-data provenance.

---

## Charts to produce first (in priority order)
1. Banner chart: same event, three venue prices + our fair prob overlaid.
2. The de-biasing stack waterfall for one long-dated 90c market.
3. Scatter: residual spread vs rules-ambiguity score (the science).
4. Top-10 divergences today, dark-theme ranked bar.
5. UMA dispute timeline / oracle-margin mini-chart for the post-mortem market.

## Distribution checklist (day 14)
- [ ] Long-form posted to own site + a Substack-style mirror.
- [ ] 10-tweet thread: 2 best charts + 8 short claims.
- [ ] Direct-send to ~30 target accounts (PM traders, crypto research, venue ops).
- [ ] One screenshot "screenshot-of-the-day" — the single ugliest divergence.
- [ ] Track every inbound in CRM sheet from day 1.