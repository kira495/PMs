# Hand-Matching CSV schema

The Phase-1 seed and training set for the matching engine. **Long format: one row per
(cluster, venue) market.** A cluster = canonical cross-venue event. Three venues per
cluster is typical; one-venue rows are valid (those become "ghost markets").

## Columns (`data/matched/template.csv`)

| column | description |
|---|---|
| `cluster_id` | Stable slug, lowercase + hyphen, e.g. `btc-above-65k-2026-08-01` |
| `canonical_event_name` | Human-readable, e.g. `Bitcoin price above $65,000 on 2026-08-01` |
| `category` | macro / crypto / election / sports / geopolitics / other |
| `venue` | `kalshi` / `polymarket` / `hyperliquid` |
| `external_id` | Ticker / condition_id / HL universe name at that venue |
| `event_ticker` | Venue's parent event id if separate (Kalshi event_ticker) |
| `question` | Verbatim market question as listed |
| `rules_text` | Full rules text, verbatim, copied into the cell |
| `resolution_source` | Verbatim `resolution_source` field, if venue exposes one |
| `expiry` | ISO 8601 UTC close/resolution time |
| `equivalence_grade` | `Exact` / `Near` / `Correlated` (see below) |
| `diff_taxonomy` | Pipe-delimited tags from: `source\|timing\|edge_cases\|authority\|clientele\|strike\|threshold`. Empty if Exact. |
| `diff_note` | One sentence on what differs, if Near/Correlated |
| `yes_bid` `yes_ask` `no_bid` `no_ask` | Snapshot quotes (0..1). Polymarket uses `best_bid`/`best_ask`; HL perp best converted separately. |
| `microprice` | Depth-weighted price after this snapshot (filled later by pricing script) |
| `devig_p` | Normalized within the outcome set (1.0 sum) |
| `fee_adj_p` | After fee adjustment |
| `carry_adj_p` | After carry adjustment |
| `fair_prob` | Final fair probability (`carry_adj_p` for headline binary) |
| `snap_at` | UTC timestamp of the snapshot these quotes came from |
| `matched_by` | `hand` / `embedding` / `claude` — provenance for the matching eval set |
| `notes` | Free-form operator notes |

## Equivalence grades

- **Exact** — same underlying event, same resolution source, same timing window, same edge-case
  handling. Bot will post these without qualifiers. Target ≥95% precision.
- **Near** — same underlying event but one of: different resolution source, slightly different
  timing window, different strike/threshold, different edge-case enumeration, or different
  clarification authority. Bot post gets a `⚠ rules diff` warning line citing `diff_note`.
- **Correlated** — same topic, structurally different contract (e.g. "Bitcoin above $65k on date"
  vs. "Bitcoin end-of-month average > $65k"). Not bot-posted. Useful as research material
  and as a negative training set for the matching engine.

## Diff taxonomy tags

| tag | what it captures |
|---|---|
| `source` | different official price-resolver / oracle / data feed |
| `timing` | different close window (intraminute vs. intraday vs. settlement T+N) |
| `edge_cases` | one venue enumerates a tie/void/early-close rule, the other doesn't |
| `authority` | different clarification authority (UMA vs. venue ops) |
| `clientele` | resolved by different population (US retail vs. crypto-native) — material for carry premium |
| `strike` | different strike / threshold level even on same underlying |
| `threshold` | different "winner" definition (e.g. ≥50% vs. >50%, superseded-by-court) |

Bundles of tags form the symptom set that the attribution engine turns into a
resolution-risk label.