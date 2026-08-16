"""Phase-2 poller: scheduled snapshots per venue, with optional DB writes.

Runs ONE polling tick (or a fixed number of ticks) when invoked. Cadence is meant
to be controlled by a systemd timer / cron entry that calls this module; we don't
sleep or daemonize from Python — keeping it boring and ops-cheap.

Per tick, for each active market we:
  1. Fetch l2 book (or best_bid/best_ask from a markets-listing call where the
     venue does not expose per-market book endpoints).
  2. Compute microprice + (optionally) the full fair-prob chain with a default
     stablecoin yield so fair_probs is populated alongside market_snapshots.
  3. Append to market_snapshots / fair_probs (no-op if DB absent — rows then live
     only in the per-tick JSON dump).
  4. Dump a per-tick JSON for forensics + bot pickup.

Cadence design notes (Phase-2 plan):
  - market metadata hourlies   -> poll_markets()   (light, full universe)
  - books/prices 1-5 min       -> poll_books()     (this poller; active subset only)
  - settlements on event       -> handled by resolution_events poller (TODO)
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from typing import Any

import httpx

import db.writer as dbw
from common import KALSHI_API_KEY, PROCESSED_DIR, get_logger
from ingest.common import RAW_DIR, get, post
from pricing.fair_prob import carry_adj, compute_chain, fee_adj

log = get_logger("ingest.poll")

DEFAULT_YIELD = 0.05      # placeholder; replace with a real curve once available
CARRY_ABOVE_DAYS = 30
# Per-venue fee assumptions for the chain. NOTE: HIP-4 fees are currently zero;
# Polymarket and Kalshi both retail-zero on the yes/no side too — fee_adj is
# effectively identity today, but the stage stays wired so we can re-tune in place.
VENUE_FEE_ROUND_TRIP = {
    "kalshi": 0.0,
    "polymarket": 0.0,
    "hyperliquid": 0.0,
}


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _years_to_expiry(expiry: str | None, now: str | None = None) -> float:
    if not expiry:
        return 0.0
    now = now or _now_iso()
    try:
        a = datetime.fromisoformat(now.replace("Z", "+00:00")).astimezone(UTC)
        b = datetime.fromisoformat(expiry.replace("Z", "+00:00")).astimezone(UTC)
        return max(0.0, (b - a).total_seconds() / (365.25 * 24 * 3600))
    except Exception:
        return 0.0


# ----- venue-specific poll ---------------------------------------------------

def poll_poly_books(client: httpx.Client, markets: list[dict]) -> list[dict]:
    """Polymarket: gamma /markets already returns best_bid + best_ask as scalars.
    To poll "the book" we re-pull the active markets slice (cheap, ~2k rows)."""
    rows = []
    snap_at = _now_iso()
    for m in markets:
        bb, ba = m.get("best_bid"), m.get("best_ask")
        bb = _to_f(bb)
        ba = _to_f(ba)
        if bb is None or ba is None or not (0.0 < bb <= ba < 1.0001):
            continue
        oid = str(m.get("id"))
        outcomes = m.get("outcomes") or []
        outcomes = _loads_safe(outcomes)
        # microprice from gamma's scalars only (depth not in markets listing)
        chain = _chain_for(bb, ba, "polymarket", m.get("endDate"))
        rows.append({
            "venue": "polymarket",
            "external_id": oid,
            "snap_at": snap_at,
            "best_bid": bb, "best_ask": ba,
            "microprice": chain.microprice,
            "fair_prob": chain.fair_prob,
            "stepwise": {
                "microprice": chain.microprice, "devig_p": chain.devig_p,
                "fee_adj_p": chain.fee_adj_p, "carry_adj_p": chain.carry_adj_p,
                "fair_prob": chain.fair_prob,
            },
            "n_outcomes": len(outcomes) or 1,
            "raw": {},
        })
    return rows


def _loads_safe(s):
    if isinstance(s, str):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return []
    return s or []


def _to_f(x) -> float | None:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def poll_hl_books(client: httpx.Client, outcome_meta: dict) -> list[dict]:
    from ingest.oneshot.hl_markets import book_summary, side_code

    rows = []
    snap_at = _now_iso()
    for o in outcome_meta.get("outcomes", []):
        oid = o["outcome"]
        book = post(client, "https://api.hyperliquid.xyz/info",
                    json={"type": "l2Book", "coin": side_code(oid, 0)})
        bs = book_summary(book)
        if bs["best_bid"] is None and bs["best_ask"] is None:
            continue
        bb, ba = bs["best_bid"], bs["best_ask"]
        if bb is None and ba is None:
            continue
        bb = bb or ba
        ba = ba or bb
        chain = _chain_for(bb, ba, "hyperliquid", None)
        rows.append({
            "venue": "hyperliquid",
            "external_id": str(oid),
            "snap_at": snap_at,
            "best_bid": bb, "best_ask": ba,
            "microprice": chain.microprice,
            "fair_prob": chain.fair_prob,
            "stepwise": {
                "microprice": chain.microprice, "devig_p": chain.devig_p,
                "fee_adj_p": chain.fee_adj_p, "carry_adj_p": chain.carry_adj_p,
                "fair_prob": chain.fair_prob,
            },
            "depth_bid_dollars": bs["depth_bid_dollars"],
            "depth_ask_dollars": bs["depth_ask_dollars"],
            "raw": {},
        })
    return rows


def poll_kalshi_books(client: httpx.Client, markets: list[dict]) -> list[dict]:
    """Kalshi markets listing includes yes_bid/yes_ask scalars. We poll the active
    open slice; per-market orderbook ladders require a separate call we add later."""
    rows = []
    snap_at = _now_iso()
    for m in markets:
        bb, ba = _to_f(m.get("yes_bid")), _to_f(m.get("yes_ask"))
        if bb is None or ba is None:
            continue
        if not (0.0 < bb <= ba < 1.0001):
            continue
        chain = _chain_for(bb, ba, "kalshi", m.get("expiration_date") or m.get("expiration_time"))
        rows.append({
            "venue": "kalshi",
            "external_id": m.get("ticker") or m.get("id"),
            "snap_at": snap_at,
            "best_bid": bb, "best_ask": ba,
            "microprice": chain.microprice,
            "fair_prob": chain.fair_prob,
            "stepwise": {
                "microprice": chain.microprice, "devig_p": chain.devig_p,
                "fee_adj_p": chain.fee_adj_p, "carry_adj_p": chain.carry_adj_p,
                "fair_prob": chain.fair_prob,
            },
            "raw": {},
        })
    return rows


def _chain_for(bid: float, ask: float, venue: str, expiry: str | None) -> Any:
    t_years = _years_to_expiry(expiry)
    yield_annual = DEFAULT_YIELD if t_years * 365.25 > CARRY_ABOVE_DAYS else 0.0
    # silence fee_adj/unused-var lint noise by calling the chain wrapper only:
    return compute_chain(
        bid, ask,
        fee_round_trip=VENUE_FEE_ROUND_TRIP.get(venue, 0.0),
        yield_annual=yield_annual,
        t_years=t_years,
    )


# ----- main ----------------------------------------------------------------

def poll_once(venues: list[str]) -> list[dict]:
    rows: list[dict] = []
    with httpx.Client() as client:
        for v in venues:
            try:
                rows.extend(_poll_venue(client, v))
            except Exception as e:
                log.error("%s poll failed: %s", v, e)
    # persist
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = PROCESSED_DIR / f"poll_{ts}.json"
    with out.open("w") as f:
        json.dump(rows, f, default=str)
    log.info("poll complete: %d rows -> %s", len(rows), out)
    _maybe_db_write(rows)
    return rows


def _poll_venue(client: httpx.Client, venue: str) -> list[dict]:
    if venue == "polymarket":
        from ingest.oneshot.poly_markets import normalize, pull_markets
        rows = pull_markets(client)
        return poll_poly_books(client, normalize(rows))
    if venue == "kalshi":
        from ingest.oneshot.kalshi_markets import normalize, pull_markets
        raw = pull_markets(client, max_pages=80)
        return poll_kalshi_books(client, normalize(raw))
    if venue == "hyperliquid":
        from ingest.oneshot.hl_markets import pull_outcome_meta
        return poll_hl_books(client, pull_outcome_meta(client))
    raise ValueError(f"unknown venue: {venue}")


def _maybe_db_write(rows: list[dict]) -> None:
    if not dbw.require_db():
        return
    conn = None
    try:
        conn = dbw._conn()
    except Exception as e:
        log.warning("DB connect failed: %s (skipping write)", e)
        return
    if conn is None:
        return
    try:
        n = 0
        for r in rows:
            dbw.insert_snapshot(
                conn, r["venue"], r["external_id"],
                snap_at=r["snap_at"],
                book=[{"px": r["best_bid"], "sz": None, "side": "bid"},
                      {"px": r["best_ask"], "sz": None, "side": "ask"}],
                microprice=r["microprice"],
                best_bid=r["best_bid"], best_ask=r["best_ask"],
                mid=(r["best_bid"] + r["best_ask"]) / 2,
                spread=r["best_ask"] - r["best_bid"],
                depth_bid_dollars=r.get("depth_bid_dollars"),
                depth_ask_dollars=r.get("depth_ask_dollars"),
                raw=r.get("raw", {}),
            )
            s = r["stepwise"]
            dbw.insert_fair_prob(
                conn, r["venue"], r["external_id"],
                snap_at=r["snap_at"],
                microprice=s["microprice"], devig_p=s["devig_p"],
                fee_model={"round_trip": VENUE_FEE_ROUND_TRIP.get(r["venue"], 0.0)},
                fee_adj_p=s["fee_adj_p"],
                carry_rate=None, time_to_expiry=None,
                carry_adj_p=s["carry_adj_p"], fair_prob=s["fair_prob"],
            )
            n += 1
        conn.commit()
        log.info("DB write: %d snapshot + fair_prob rows", n)
    except Exception as e:
        log.error("DB write aborted: %s", e)
        conn.rollback()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--venues", default="polymarket,hyperliquid",
                   help="comma-separated: polymarket,kalshi,hyperliquid")
    p.add_argument("--ticks", type=int, default=1,
                   help="number of poll ticks in this invocation (with --interval-sec between)")
    p.add_argument("--interval-sec", type=float, default=0)
    args = p.parse_args()
    import time
    venues = [v.strip() for v in args.venues.split(",") if v.strip()]
    for _ in range(args.ticks):
        poll_once(venues)
        if args.interval_sec:
            time.sleep(args.interval_sec)


if __name__ == "__main__":
    main()


# silence unused-import lint for re-exported helpers (feels cleaner than __all__ tricks)
_ = (carry_adj, fee_adj, get, post, KALSHI_API_KEY, RAW_DIR)