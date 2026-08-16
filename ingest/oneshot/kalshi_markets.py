"""One-shot pull of Kalshi market list + metadata.

Kalshi exposes public market metadata via `https://api.elections.kalshi.com/trade-api/v2/markets`.
This endpoint historically returns publicly readable market rows; some fields (order book
depth) require an API key. If KALSHI_API_KEY is set we pass it, otherwise we proceed
unauthenticated and log loudly.

Output: data/raw/kalshi_markets_<ts>.json + data/raw/kalshi_markets_summary_<ts>.csv
"""
from __future__ import annotations

import httpx

from common import KALSHI_API_KEY, get_logger
from ingest.common import RAW_DIR, get, write_csv, write_json_rows

log = get_logger("ingest.kalshi")

BASE = "https://api.elections.kalshi.com/trade-api/v2"


def _headers() -> dict[str, str]:
    h = {"Accept": "application/json"}
    if KALSHI_API_KEY:
        h["Authorization"] = f"Bearer {KALSHI_API_KEY}"
    return h


def pull_markets(
    client: httpx.Client,
    cursor: str | None = None,
    limit: int = 1000,
    status: str = "open",
    max_pages: int = 80,
) -> list[dict]:
    """`status` filter narrows the (very large) default result set. Acceptable Kalshi
    values include: open, closed, settled. Set status="" or None to pull everything."""
    markets: list[dict] = []
    page = 0
    while True:
        page += 1
        params: dict[str, object] = {"limit": limit}
        if status:
            params["status"] = status
        if cursor:
            params["cursor"] = cursor
        try:
            payload = get(client, f"{BASE}/markets", params=params, headers=_headers())
        except httpx.HTTPStatusError as e:
            log.error("kalshi markets failed: %s %s", e.response.status_code, e.response.text[:300])
            break
        rows = payload.get("markets") or []
        markets.extend(rows)
        log.info("kalshi page %d: +%d (total %d)", page, len(rows), len(markets))
        cursor = payload.get("cursor")
        if not cursor or not rows or page >= max_pages:
            break
    return markets


def normalize(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "venue": "kalshi",
            "external_id": r.get("ticker") or r.get("id"),
            "event_ticker": r.get("event_ticker"),
            "question": r.get("title") or r.get("question"),
            "rules_text": r.get("rules_primary") or r.get("rules") or "",
            "resolution_source": r.get("settled_resolution_source") or r.get("resolution_source"),
            "expiry": r.get("expiration_date") or r.get("expiration_time"),
            "status": r.get("status"),
            "yes_bid": r.get("yes_bid"),
            "yes_ask": r.get("yes_ask"),
            "no_bid": r.get("no_bid"),
            "no_ask": r.get("no_ask"),
            "volume": r.get("volume"),
            "open_interest": r.get("open_interest"),
        })
    return out


def main() -> None:
    with httpx.Client(headers=_headers()) as client:
        rows = pull_markets(client)
    if not rows:
        log.warning("no rows pulled; check endpoint/auth. aborting.")
        return
    norm = normalize(rows)
    write_json_rows(norm, "kalshi_markets")
    write_csv(norm, RAW_DIR / "kalshi_markets_summary.csv")
    log.info("kalshi done: %d markets", len(norm))


if __name__ == "__main__":
    main()