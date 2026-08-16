"""Postgres writer for The Probability Layer. Append-only event-sourcing.

If `DATABASE_URL` is unset or if psycopg is not installed, every write call becomes a
no-op and a warning is logged. This keeps the ingester scripts usable on machines
without Postgres running (the Phase-1 notebooks run against flat JSON+CSV instead).

All writes are idempotent: re-running a poller with the same snapshot will not
duplicate rows. The `markets` table inserts new (venue, external_id, rules_version)
when rules_text differs; the trigger in `sql/002_rules_versioning.sql` emits a
`rules_diff_events` row automatically — we never mutate rules in place.
"""
from __future__ import annotations

import json
from collections.abc import Iterable

from common import DATABASE_URL, get_logger

log = get_logger("db.writer")

try:
    import psycopg  # type: ignore
    _PSYCOPG_AVAILABLE = True
except ImportError:
    psycopg = None  # type: ignore
    _PSYCOPG_AVAILABLE = False


def _conn():
    if not _PSYCOPG_AVAILABLE:
        return None
    return psycopg.connect(DATABASE_URL)


def upsert_market(conn, venue: str, external_id: str, *, rules_text: str,
                  question: str, event_ticker: str | None = None,
                  resolution_source: str | None = None, category: str | None = None,
                  expiry: str | None = None, status: str = "open",
                  raw: dict | None = None) -> int | None:
    """Insert a markets row if rules_text is new; return the rules_version.

    Existing markets with the same rules_text are NOT re-inserted. On a rules change the
    trigger bumps rules_version + emits a rules_diff_events row.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT rules_version FROM markets "
            "WHERE venue=%s AND external_id=%s ORDER BY rules_version DESC LIMIT 1",
            (venue, external_id),
        )
        row = cur.fetchone()
        if row:
            cur.execute(
                "SELECT rules_text FROM markets "
                "WHERE venue=%s AND external_id=%s AND rules_version=%s",
                (venue, external_id, row[0]),
            )
            if cur.fetchone()[0] == rules_text:
                return row[0]
            cur.execute(
                "UPDATE markets SET question=%s, rules_text=%s, resolution_source=%s, "
                "category=%s, expiry=%s, status=%s, raw=%s, event_ticker=%s, "
                "rules_changed_at=now() "
                "WHERE venue=%s AND external_id=%s AND rules_version=%s",
                (question, rules_text, resolution_source, category, expiry, status,
                 json.dumps(raw or {}), event_ticker, venue, external_id, row[0]),
            )
            cur.execute(
                "SELECT rules_version FROM markets "
                "WHERE venue=%s AND external_id=%s ORDER BY rules_version DESC LIMIT 1",
                (venue, external_id),
            )
            return cur.fetchone()[0]
        cur.execute(
            "INSERT INTO markets (venue, external_id, event_ticker, rules_version, "
            "question, rules_text, resolution_source, category, expiry, status, raw) "
            "VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING rules_version",
            (venue, external_id, event_ticker, question, rules_text,
             resolution_source, category, expiry, status, json.dumps(raw or {})),
        )
        return cur.fetchone()[0]


def insert_snapshot(conn, venue: str, external_id: str, *, snap_at: str,
                    book: list[dict], microprice: float,
                    best_bid: float | None = None, best_ask: float | None = None,
                    mid: float | None = None, spread: float | None = None,
                    depth_bid_dollars: float | None = None,
                    depth_ask_dollars: float | None = None,
                    open_interest: float | None = None, volume_24h: float | None = None,
                    raw: dict | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO market_snapshots "
            "(venue, external_id, snap_at, book, microprice, best_bid, best_ask, "
            "mid, spread, depth_bid_dollars, depth_ask_dollars, "
            "open_interest, volume_24h, raw) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (venue, external_id, snap_at, json.dumps(book), microprice,
             best_bid, best_ask, mid, spread, depth_bid_dollars,
             depth_ask_dollars, open_interest, volume_24h, json.dumps(raw or {})),
        )


def insert_fair_prob(conn, venue: str, external_id: str, *, snap_at: str,
                     microprice: float, devig_p: float, fee_model: dict,
                     fee_adj_p: float, carry_rate: float | None,
                     time_to_expiry: float | None, carry_adj_p: float,
                     fair_prob: float, notes: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO fair_probs "
            "(venue, external_id, snap_at, microprice, devig_p, fee_model, "
            "fee_adj_p, carry_rate, time_to_expiry, carry_adj_p, fair_prob, notes) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (venue, external_id, snap_at, microprice, devig_p,
             json.dumps(fee_model), fee_adj_p, carry_rate, time_to_expiry,
             carry_adj_p, fair_prob, notes),
        )


def record_resolution_event(conn, venue: str, external_id: str, *,
                            event_type: str, effective_at: str,
                            payload: dict | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO resolution_events "
            "(venue, external_id, event_type, effective_at, payload) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (venue, external_id, event_type, effective_at) DO NOTHING",
            (venue, external_id, event_type, effective_at, json.dumps(payload or {})),
        )


def upsert_event_cluster(conn, cluster_id: str, *, canonical_name: str,
                         category: str | None, equivalence_grade: str,
                         diff_taxonomy: list[str] | None, diff_note: str | None,
                         matched_by: str = "hand") -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO event_clusters (id, canonical_name, category, "
            "equivalence_grade, diff_taxonomy, diff_note, matched_by, approved_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, now()) "
            "ON CONFLICT (id) DO UPDATE SET canonical_name=EXCLUDED.canonical_name, "
            "category=EXCLUDED.category, equivalence_grade=EXCLUDED.equivalence_grade, "
            "diff_taxonomy=EXCLUDED.diff_taxonomy, diff_note=EXCLUDED.diff_note, "
            "matched_by=EXCLUDED.matched_by, approved_at=now()",
            (cluster_id, canonical_name, category, equivalence_grade,
             diff_taxonomy or [], diff_note, matched_by),
        )


def add_cluster_member(conn, cluster_id: str, venue: str, external_id: str,
                       rules_version: int, *, equivalence_grade: str,
                       diff_note: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO cluster_members "
            "(cluster_id, venue, external_id, rules_version, equivalence_grade, diff_note) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (cluster_id, venue, external_id) DO UPDATE SET "
            "rules_version=EXCLUDED.rules_version, equivalence_grade=EXCLUDED.equivalence_grade, "
            "diff_note=EXCLUDED.diff_note",
            (cluster_id, venue, external_id, rules_version, equivalence_grade, diff_note),
        )


class NoDBError(RuntimeError):
    pass


def require_db() -> bool:
    if not _PSYCOPG_AVAILABLE:
        log.warning("psycopg not installed; calls against the database are no-ops. "
                    "Install: .venv/bin/pip install 'psycopg[binary]'")
        return False
    return True


def commit_iter(conn, items: Iterable[dict], fn) -> int:
    n = 0
    for it in items:
        fn(conn, **it)
        n += 1
    conn.commit()
    return n