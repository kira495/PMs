"""One-shot pull of Polymarket market list via the Gamma API.

Gamma is public, no key. We paginate until exhausted. We capture full rules text
(description, market_slug) plus scalar price/quote fields where present.

Output: data/raw/poly_markets_<ts>.json + data/raw/poly_markets_summary_<ts>.csv
"""
from __future__ import annotations

import httpx

from common import get_logger
from ingest.common import RAW_DIR, get, write_csv, write_json_rows

log = get_logger("ingest.poly")

BASE = "https://gamma-api.polymarket.com"


def pull_markets(client: httpx.Client, limit: int = 100, offset: int = 0) -> list[dict]:
    all_rows: list[dict] = []
    while True:
        params = {"limit": limit, "offset": offset, "active": "true"}
        try:
            rows = get(client, f"{BASE}/markets", params=params)
        except httpx.HTTPStatusError as e:
            log.error("gamma markets failed: %s %s", e.response.status_code, e.response.text[:300])
            break
        if not rows:
            break
        all_rows.extend(rows)
        log.info("gamma page: +%d (total %d)", len(rows), len(all_rows))
        if len(rows) < limit:
            break
        offset += limit
    return all_rows


def _first_outcome(r: dict) -> dict:
    """Polymarket multi-outcome: pull the first CLOB outcome token info if present.
    For fair-prob work we usually want the full outcome set per event; `events` endpoint
    is richer but `markets` gives us the book scalar columns directly.
    """
    outcomes = r.get("outcomes") or []
    outcome_prices = r.get("outcomePrices") or []
    tokens = r.get("clobTokenIds") or []
    if outcomes and isinstance(outcomes, list):
        # outcomes is a JSON string sometimes; handle both
        if isinstance(outcomes, str):
            import json
            try:
                outcomes = json.loads(outcomes)
            except json.JSONDecodeError:
                outcomes = []
        if isinstance(outcome_prices, str):
            import json
            try:
                outcome_prices = json.loads(outcome_prices)
            except json.JSONDecodeError:
                outcome_prices = []
        if isinstance(tokens, str):
            import json
            try:
                tokens = json.loads(tokens)
            except json.JSONDecodeError:
                tokens = []
    return {
        "outcomes": outcomes,
        "outcome_prices": outcome_prices,
        "clob_token_ids": tokens,
    }


def normalize(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        oc = _first_outcome(r)
        out.append({
            "venue": "polymarket",
            "external_id": r.get("id"),
            "question": r.get("question"),
            "rules_text": r.get("description") or "",
            "resolution_source": r.get("umacResolution") or r.get("umaResolutionSourceDescription"),
            "expiry": r.get("endDate"),
            "status": (r.get("active") and "active") or r.get("closed") and "closed" or None,
            "outcomes": oc["outcomes"],
            "outcome_prices": oc["outcome_prices"],
            "clob_token_ids": oc["clob_token_ids"],
            "best_bid": r.get("bestBid"),
            "best_ask": r.get("bestAsk"),
            "volume": r.get("volumeNum") or r.get("volume"),
            "liquidity": r.get("liquidityNum") or r.get("liquidity"),
            "condition_id": r.get("conditionId"),
        })
    return out


def main() -> None:
    with httpx.Client() as client:
        rows = pull_markets(client)
    if not rows:
        log.warning("no rows pulled; check endpoint.")
        return
    norm = normalize(rows)
    write_json_rows(norm, "poly_markets")
    flat = []
    for m in norm:
        skip = ("outcomes", "outcome_prices", "clob_token_ids")
        row = {k: v for k, v in m.items() if k not in skip}
        row["n_outcomes"] = len(m["outcomes"] or [])
        flat.append(row)
    write_csv(flat, RAW_DIR / "poly_markets_summary.csv")
    log.info("poly done: %d markets", len(norm))


if __name__ == "__main__":
    main()