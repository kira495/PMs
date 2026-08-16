"""One-shot pull of Hyperliquid HIP-4 outcome markets.

Endpoints (all POST to https://api.hyperliquid.xyz/info, all public, no key):
  - {"type": "meta"}                    perp universe
  - {"type": "metaAndAssetCtxs"}        joined perp universe + per-asset context
  - {"type": "outcomeMeta"}             HIP-4 questions + outcomes (the actual prediction markets)
  - {"type": "l2Book", "coin": "#<id>"} l2 book per outcome side;
    encoding = 10 * outcome_id + side; side 0 = first sideSpecs entry
    (usually Yes), side 1 = second

HIP-4 asset-id convention (from the asset-ids doc):
    coin         = "#<encoding>"     where encoding = 10 * outcome + side
    asset_id     = 100_000_000 + encoding

Each outcome's two sides (Yes/No) are a merged book. We pull both sides and use the
side 0 ("Yes") book as the headline fair-prob input.

Output:
  data/raw/hl_outcome_meta_<ts>.json          full outcomeMeta payload
  data/raw/hl_markets_<ts>.json               per-outcome normalized rows
  data/raw/hl_markets_summary_<ts>.csv        flat CSV for hand-matching
"""
from __future__ import annotations

from typing import Any

import httpx

from common import get_logger
from ingest.common import RAW_DIR, post, write_csv, write_json_rows

log = get_logger("ingest.hl")

URL = "https://api.hyperliquid.xyz/info"
HIP4_VENUE = "hyperliquid"


def _info(client: httpx.Client, payload: dict) -> Any:
    return post(client, URL, json=payload)


def pull_outcome_meta(client: httpx.Client) -> dict:
    return _info(client, {"type": "outcomeMeta"})


def pull_book(client: httpx.Client, coin_code: str) -> dict | None:
    try:
        return _info(client, {"type": "l2Book", "coin": coin_code})
    except httpx.HTTPStatusError as e:
        log.warning(
            "book %s failed: %s %s",
            coin_code,
            e.response.status_code,
            e.response.text[:120],
        )
        return None


def side_code(outcome_id: int, side: int) -> str:
    # asset-id convention: encoding = 10 * outcome + side; coin = "#<encoding>"
    return f"#{10 * outcome_id + side}"


def book_summary(book: dict | None) -> dict:
    """Return best_bid/best_ask/depth_dollars from a HIP-4 l2Book response.

    The book response has `levels: [bids, asks]` where each level is {px, sz, n}.
    `sz` is in outcome-token units; to convert to quote dollars we multiply by px
    (since each token settles to 1 USDC and is priced 0..1, notional = sz * px).
    """
    if not book or "levels" not in book:
        return {"best_bid": None, "best_ask": None,
                "depth_bid_dollars": 0.0, "depth_ask_dollars": 0.0}
    bids, asks = book["levels"][0], book["levels"][1]
    best_bid = float(bids[0]["px"]) if bids else None
    best_ask = float(asks[0]["px"]) if asks else None
    depth_bid = sum(float(lv["px"]) * float(lv["sz"]) for lv in bids)
    depth_ask = sum(float(lv["px"]) * float(lv["sz"]) for lv in asks)
    return {
        "best_bid": best_bid, "best_ask": best_ask,
        "depth_bid_dollars": round(depth_bid, 2),
        "depth_ask_dollars": round(depth_ask, 2),
    }


def normalize(outcome_meta: dict, books: dict[int, dict]) -> list[dict]:
    rows = []
    # link outcomes -> their parent question via fallbackOutcome / namedOutcomes
    question_lookup = {q["question"]: q for q in outcome_meta.get("questions", [])}
    # build a map outcome_id -> question_id by scanning namedOutcomes
    oid_to_qid: dict[int, int] = {}
    for q in outcome_meta.get("questions", []):
        for named in q.get("namedOutcomes") or []:
            oid = named.get("id") if isinstance(named, dict) else named
            if oid is not None:
                oid_to_qid[int(oid)] = q["question"]
        # fallback outcome also belongs to this question
        if q.get("fallbackOutcome") is not None:
            oid_to_qid[int(q["fallbackOutcome"])] = q["question"]

    for o in outcome_meta.get("outcomes", []):
        oid = o["outcome"]
        side_specs = o.get("sideSpecs") or []
        yes_name = side_specs[0]["name"] if side_specs else "Yes"
        no_name = side_specs[1]["name"] if len(side_specs) > 1 else "No"
        bs = book_summary(books.get(oid))
        qid = oid_to_qid.get(oid)
        q = question_lookup.get(qid, {})
        expiry_iso = (
        _parse_expiry_from_desc(o.get("description") or "")
        or _parse_expiry_from_desc(q.get("description") or "")
    )
        rows.append({
            "venue": HIP4_VENUE,
            "external_id": str(oid),
            "event_ticker": str(qid) if qid is not None else "",
            "question": q.get("name") or o.get("name", ""),
            "outcome_name": o.get("name"),
            "outcome_description": o.get("description", ""),
            "rules_text": q.get("description") or o.get("description") or "",
            "resolution_source": "hyperliquid-validator-deterministic",
            "expiry": expiry_iso,
            "status": "open",
            "side_yes_name": yes_name,
            "side_no_name": no_name,
            "quote_token": o.get("quoteToken"),
            "best_bid": bs["best_bid"],
            "best_ask": bs["best_ask"],
            "depth_bid_dollars": bs["depth_bid_dollars"],
            "depth_ask_dollars": bs["depth_ask_dollars"],
        })
    return rows


def _parse_expiry_from_desc(desc: str) -> str | None:
    """Best-effort: HIP-4 description often has 'expiry:YYYYMMDD-HHMM' (UTC) for recurring
    outcomes. Returns ISO 8601 or None."""
    import re
    m = re.search(r"expiry:(\d{8})-(\d{4})", desc)
    if not m:
        return None
    d, t = m.group(1), m.group(2)
    # 20260722-0600 -> 2026-07-22T06:00:00Z
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}T{t[:2]}:{t[2:4]}:00Z"


def main() -> None:
    with httpx.Client() as client:
        meta = pull_outcome_meta(client)
        books: dict[int, dict] = {}
        for o in meta.get("outcomes", []):
            oid = o["outcome"]
            books[oid] = pull_book(client, side_code(oid, 0))  # Yes side (side 0)
    write_json_rows([meta], "hl_outcome_meta")
    norm = normalize(meta, books)
    write_json_rows(norm, "hl_markets")
    write_csv(norm, RAW_DIR / "hl_markets_summary.csv")
    with_books = [r for r in norm if r["best_bid"] is not None or r["best_ask"] is not None]
    log.info("hl done: %d outcomes, %d with live Yes books", len(norm), len(with_books))


if __name__ == "__main__":
    main()