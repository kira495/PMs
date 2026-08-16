"""Rules-diff alert: detect rules_text changes between consecutive market metadata pulls.

Two detection paths:
  - DB present: `dbw.upsert_market()` per market on each metadata pull. The trigger in
    `sql/002_rules_versioning.sql` automatically inserts a `rules_diff_events` row when
    rules_text changes. This module then reads unposted events and produces a bot-ready
    alert stream.
  - DB absent: diff against the previous JSON dump under `data/raw/<venue>_markets_*.json`.
    Emit to `data/processed/rules_diff_<ts>.json`. (Sufficient for the operator's daily
    manual review; the bot doesn't run until Phase 2.4 anyway.)

The output feed is intentionally a separate stream from the per-snapshot fair-prob
data — diff events are a publishable artifact (the highest-value alert in the product),
not just a database row.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from common import PROCESSED_DIR, RAW_DIR, get_logger

log = get_logger("match.rules_alert")


@dataclass
class RulesDiffAlert:
    venue: str
    external_id: str
    event_ticker: str | None
    question: str
    old_rules_version: int | None
    new_rules_version: int
    old_rules_head: str
    new_rules_head: str
    detected_at: str


def _load_markets_dump(venue: str) -> tuple[Path | None, list[dict]]:
    name = {"polymarket": "poly_markets",
            "kalshi": "kalshi_markets",
            "hyperliquid": "hl_markets"}[venue]
    files = sorted(RAW_DIR.glob(f"{name}*.json"))
    if not files:
        return None, []
    with files[-1].open() as f:
        return files[-1], json.load(f)


def _previous_dump_path(venue: str, current: Path | None) -> Path | None:
    name = {"polymarket": "poly_markets",
            "kalshi": "kalshi_markets",
            "hyperliquid": "hl_markets"}[venue]
    files = sorted(RAW_DIR.glob(f"{name}*.json"))
    if len(files) < 2 or current is None:
        return None
    # one before the current
    prior = files[-2] if files[-1] == current else files[-1]
    return prior if prior != current else None


def detect_offline_changes(venues: list[str]) -> list[RulesDiffAlert]:
    """Pure JSON-diff based detection. Compares latest dump to one prior.

    Returns DiffAlerts for every (venue, external_id) whose rules_text differs between
    dumps. Markets present in the new dump but absent in the prior are *not* alerts —
    the bot-impactful signal is changes to existing markets, not new listings.
    """
    from datetime import UTC, datetime
    alerts: list[RulesDiffAlert] = []
    for venue in venues:
        cur_path, cur = _load_markets_dump(venue)
        prev_path = _previous_dump_path(venue, cur_path)
        if prev_path is None or cur_path is None:
            log.info("rules-diff: %s needs >=2 dumps; skipping", venue)
            continue
        with prev_path.open() as f:
            prev = json.load(f)
        prev_idx = {str(r.get("external_id")): r for r in prev if r.get("external_id")}
        for r in cur:
            ext_id = str(r.get("external_id"))
            if not ext_id:
                continue
            prev_r = prev_idx.get(ext_id)
            if prev_r is None:
                continue
            prev_rules = (prev_r.get("rules_text") or "") + " " + (prev_r.get("question") or "")
            cur_rules = (r.get("rules_text") or "") + " " + (r.get("question") or "")
            if prev_rules != cur_rules:
                alerts.append(RulesDiffAlert(
                    venue=venue,
                    external_id=ext_id,
                    event_ticker=r.get("event_ticker"),
                    question=(r.get("question") or "")[:200],
                    old_rules_version=None,
                    new_rules_version=1,
                    old_rules_head=(prev_r.get("rules_text") or "")[:500],
                    new_rules_head=(r.get("rules_text") or "")[:500],
                    detected_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ))
    return alerts


def read_pending_db_alerts(limit: int = 50) -> list[dict]:
    """When DB is present, read unposted rules_diff_events.

    Returns list of dicts ready for bot pickup. Caller marks them posted_to_bot=true
    after posting (separate function to avoid race on the bot side).
    """
    try:
        import psycopg  # type: ignore

        from common import DATABASE_URL
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT venue, external_id, new_version, old_version, diff_summary, "
                    "detected_at FROM rules_diff_events "
                    "WHERE posted_to_bot=false ORDER BY detected_at ASC LIMIT %s",
                    (limit,),
                )
                return [
                    {
                        "venue": r[0], "external_id": r[1],
                        "new_version": r[2], "old_version": r[3],
                        "diff_summary": r[4], "detected_at": r[5].isoformat() if r[5] else None,
                    }
                    for r in cur.fetchall()
                ]
    except ImportError:
        log.warning("psycopg not installed; cannot read DB rules_diff_events")
        return []
    except Exception as e:
        log.error("DB alert read failed: %s", e)
        return []


def mark_db_alert_posted(venue: str, external_id: str, new_version: int) -> None:
    try:
        import psycopg  # type: ignore

        from common import DATABASE_URL
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE rules_diff_events SET posted_to_bot=true "
                    "WHERE venue=%s AND external_id=%s AND new_version=%s",
                    (venue, external_id, new_version),
                )
                conn.commit()
    except Exception as e:
        log.error("mark_db_alert_posted failed: %s", e)


def write_offline_alerts(alerts: list[RulesDiffAlert]) -> Path | None:
    if not alerts:
        return None
    from datetime import UTC, datetime
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = PROCESSED_DIR / f"rules_diff_{ts}.json"
    with out.open("w") as f:
        json.dump([asdict(a) for a in alerts], f, indent=2)
    log.info("wrote %d rules-diff alerts -> %s", len(alerts), out)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="Detect & emit rules-diff alerts")
    p.add_argument("--venues", default="polymarket,kalshi,hyperliquid")
    args = p.parse_args()
    venues = [v.strip() for v in args.venues.split(",") if v.strip()]
    alerts = detect_offline_changes(venues)
    out = write_offline_alerts(alerts)
    if alerts:
        print(f"\n{len(alerts)} rules-text change(s) detected:")
        for a in alerts[:10]:
            print(f"  {a.venue}:{a.external_id}  {a.question[:80]}")
        if out is not None:
            print(f"\nFull feed: {out}")
    else:
        print("No rules-text changes detected (need >=2 dumps per venue to diff).")


if __name__ == "__main__":
    main()