-- The Probability Layer — initial schema.
-- Postgres 16 + TimescaleDB. One DB, no Kafka, no k8s. Event-sourced where it matters.

-- extensions -----------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS timescaledb;  -- if not installed, comment out + see note in docs

-- venues ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS venues (
    id            text PRIMARY KEY,                       -- kalshi / polymarket / hyperliquid
    display_name  text NOT NULL,
    fee_model     jsonb NOT NULL DEFAULT '{}'::jsonb,     -- {"pct":0.0, "min_cents":1, ...}
    oracle_model  text NOT NULL,                          -- uma / centralized / validator-deterministic
    homepage      text,
    notes         text,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- markets + rules versioning -------------------------------------------------
-- Rules-text change history is first-class: any change creates a new row here keyed
-- by (venue, external_id, rules_version). The matching engine + bot key off the latest.
CREATE TABLE IF NOT EXISTS markets (
    venue            text NOT NULL REFERENCES venues(id),
    external_id      text NOT NULL,
    event_ticker     text,                                -- Kalshi's parent event, etc.
    rules_version    int  NOT NULL DEFAULT 1,
    question         text NOT NULL,
    rules_text       text NOT NULL,
    resolution_source text,
    category         text,
    expiry           timestamptz,
    status           text NOT NULL DEFAULT 'open',        -- open / halted / disputed / resolved
    first_seen_at    timestamptz NOT NULL DEFAULT now(),
    rules_changed_at timestamptz NOT NULL DEFAULT now(),
    raw              jsonb NOT NULL DEFAULT '{}'::jsonb,   -- full API record, for forensics
    PRIMARY KEY (venue, external_id, rules_version)
);
CREATE INDEX IF NOT EXISTS markets_ext_idx          ON markets(venue, external_id);
CREATE INDEX IF NOT EXISTS markets_status_expiry_idx ON markets(status, expiry);
-- Rules-text trigger: insert a new rules_version row instead of mutating existing one.
-- (Trigger body lives in 002_rules_versioning.sql to keep this file readable.)

-- canonical cross-venue event + membership -----------------------------------
CREATE TABLE IF NOT EXISTS event_clusters (
    id              text PRIMARY KEY,                     -- btc-above-65k-2026-08-01
    canonical_name  text NOT NULL,
    category        text,
    equivalence_grade text NOT NULL CHECK (equivalence_grade IN ('Exact','Near','Correlated')),
    diff_taxonomy   text[],                               -- {source,timing,edge_cases,...}
    diff_note       text,
    matched_by      text NOT NULL DEFAULT 'hand',
    approved_at     timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cluster_members (
    cluster_id      text NOT NULL REFERENCES event_clusters(id) ON DELETE CASCADE,
    venue           text NOT NULL REFERENCES venues(id),
    external_id     text NOT NULL,
    rules_version   int  NOT NULL,                        -- which rules snapshot we matched against
    equivalence_grade text NOT NULL,                      -- per-member grade (cluster grade = worst)
    diff_note       text,
    PRIMARY KEY (cluster_id, venue, external_id),
    FOREIGN KEY (venue, external_id, rules_version) REFERENCES markets(venue, external_id, rules_version)
);

-- market_snapshots (hypertable) ---------------------------------------------
-- Book + derived microprice every polling tick. 1-5 min granularity detected. Append-only.
CREATE TABLE IF NOT EXISTS market_snapshots (
    venue           text      NOT NULL,
    external_id     text      NOT NULL,
    snap_at         timestamptz NOT NULL,
    book            jsonb NOT NULL,                        -- full ladder [{price, size, side}]
    microprice      numeric(10,6) NOT NULL,
    best_bid        numeric(10,6),
    best_ask        numeric(10,6),
    mid             numeric(10,6),
    spread          numeric(10,6),
    depth_bid_dollars numeric(20,2),
    depth_ask_dollars numeric(20,2),
    open_interest   numeric(20,2),
    volume_24h      numeric(20,2),
    raw             jsonb NOT NULL DEFAULT '{}'::jsonb
);
SELECT create_hypertable('market_snapshots', 'snap_at',
       if_not_exists => true, chunk_time_interval => interval '1 day');
CREATE INDEX IF NOT EXISTS market_snapshots_market_time_idx
    ON market_snapshots(venue, external_id, snap_at DESC);

-- fair_probs (stepwise, auditable) -------------------------------------------
-- Every adjustment stage is recorded. Downstream never sees raw prices, only the chain.
CREATE TABLE IF NOT EXISTS fair_probs (
    venue           text      NOT NULL,
    external_id     text      NOT NULL,
    snap_at         timestamptz NOT NULL,
    microprice      numeric(10,6) NOT NULL,
    devig_p         numeric(10,6) NOT NULL,                -- sum-to-1 within outcome set
    fee_model       jsonb NOT NULL,
    fee_adj_p       numeric(10,6) NOT NULL,
    carry_rate      numeric(10,6),                         -- annualized stablecoin yield used
    time_to_expiry  numeric(10,4),                        -- years
    carry_adj_p     numeric(10,6) NOT NULL,
    fair_prob       numeric(10,6) NOT NULL,                -- final headline number
    notes           text
);
SELECT create_hypertable('fair_probs', 'snap_at',
       if_not_exists => true, chunk_time_interval => interval '7 days');
CREATE INDEX IF NOT EXISTS fair_probs_market_time_idx
    ON fair_probs(venue, external_id, snap_at DESC);

-- divergences (analytics, joined off clusters + fair_probs) -------------------
CREATE TABLE IF NOT EXISTS divergences (
    id              bigserial PRIMARY KEY,
    cluster_id      text NOT NULL REFERENCES event_clusters(id) ON DELETE CASCADE,
    snap_at         timestamptz NOT NULL,
    residual_spread numeric(10,6) NOT NULL,                -- max-min fair_prob across members
    executable_size numeric(20,2) NOT NULL,                -- min depth across two venues, dollars
    attribution_tag text,                                  -- liquidity / rules / resolution_premium / clientele
    status          text NOT NULL DEFAULT 'new',            -- new / posted / closed / false_positive
    posted_at       timestamptz,
    closed_at       timestamptz,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS divergences_status_idx      ON divergences(status);
CREATE INDEX IF NOT EXISTS divergences_cluster_time_idx ON divergences(cluster_id, snap_at DESC);

-- resolution_events (disputes, votes, outcomes) ------------------------------
-- Feeds Resolution Risk Ratings (priors) + UMA Watch posts.
CREATE TABLE IF NOT EXISTS resolution_events (
    id              bigserial PRIMARY KEY,
    venue           text NOT NULL,
    external_id     text NOT NULL,
    event_type      text NOT NULL,                         -- disputed / vote / halted / resolved / overturned
    effective_at    timestamptz NOT NULL,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (venue, external_id, event_type, effective_at)
);
CREATE INDEX IF NOT EXISTS resolution_events_market_idx ON resolution_events(venue, external_id);

-- rules_diff_events (the highest-value alert in the product) ----------------
-- Append-only log: rules_text version diff per market.
CREATE TABLE IF NOT EXISTS rules_diff_events (
    venue           text NOT NULL,
    external_id     text NOT NULL,
    new_version     int  NOT NULL,
    old_version     int,
    diff_summary    text,                                  -- Claude-generated short diff
    detected_at     timestamptz NOT NULL DEFAULT now(),
    posted_to_bot   boolean NOT NULL DEFAULT false,
    PRIMARY KEY (venue, external_id, new_version)
);

-- seed rows ------------------------------------------------------------------
INSERT INTO venues(id, display_name, fee_model, oracle_model, homepage, notes)
VALUES
  ('kalshi',     'Kalshi',       jsonb_build_object('pct',0, 'min_cents',1, 'notes','no per-side fee for retail; effective spread via maker/taker & basis'),
   'centralized', 'https://kalshi.com', 'CFTC-regulated DPHM; US-only clients'),
  ('polymarket', 'Polymarket',   jsonb_build_object('pct',0, 'notes','gas + AMM slippage; effective spread via depth'),
   'uma',         'https://polymarket.com', 'Polygon; UMA optimistic oracle'),
  ('hyperliquid','Hyperliquid',  jsonb_build_object('maker_bps',0, 'taker_bps',3, 'notes','HIP-4 outcome markets share perp fee schedule'),
   'validator-deterministic','https://hyperliquid.xyz','on-validator settlement; HIP-4 outcome markets')
ON CONFLICT (id) DO NOTHING;

-- migrations note -----------------------------------------------------------
-- Run with: psql "$DATABASE_URL" -f sql/001_init.sql
-- TimescaleDB absent? create_hypertable calls will throw; set `USE_TIMESCALE=false`
-- in env and rerun with the *_plain.sql variant (TODO: write if Hetzner PG-only VPS).