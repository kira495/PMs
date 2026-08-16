"""Candidate generation for the matching engine.

Primary path: Qdrant (one collection per venue) with cosine similarity.
Fallback path: an in-memory list + brute-force cosine similarity, sufficient for
the Phase-1 universe (~2k markets per venue) and runs anywhere.

The contract:
  - `index_venue(venue, markets)` builds/replaces the venue index.
  - `query(venue, market, k, expiry_window_days)` returns the top-k candidate
    markets in *that* venue for the *query* market's text (which may be from a
    different venue). Candidates fall within `expiry_window_days` of the query's
    expiry. Expiry filtering lives here, before the Claude rules-diff stage, so we
    don't pay Claude cost on temporally-mismatched pairs.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from common import QDRANT_URL, get_logger
from match.embed import embed_batch

log = get_logger("match.candidates")

# Qdrant lazily imported — same degraded-mode pattern as embed.py.
_QDRANT_CLIENT = None
_USING_FALLBACK: bool | None = None


def _qdrant():
    global _QDRANT_CLIENT, _USING_FALLBACK
    if _USING_FALLBACK is False:
        return _QDRANT_CLIENT
    if _USING_FALLBACK is True:
        return None
    try:
        from qdrant_client import QdrantClient  # type: ignore
        _QDRANT_CLIENT = QdrantClient(url=QDRANT_URL)
        # cheap ping to validate connectivity
        _QDRANT_CLIENT.get_collections()
        _USING_FALLBACK = False
        log.info("Qdrant ready at %s", QDRANT_URL)
        return _QDRANT_CLIENT
    except ImportError:
        _USING_FALLBACK = True
        log.warning("qdrant_client not installed; using in-memory candidate index. "
                    "Install with .venv/bin/pip install qdrant-client")
        return None
    except Exception as e:
        _USING_FALLBACK = True
        log.warning("Qdrant unavailable (%s); using in-memory candidate index.", e)
        return None


def _market_text(market: dict) -> str:
    """The text we embed — question + rules_text + event name. Stripped to avoid
    trivial whitespace divergences between venues."""
    parts = [
        str(market.get("question") or ""),
        str(market.get("rules_text") or ""),
        str(market.get("event_ticker") or ""),
        str(market.get("outcome_name") or ""),
        str(market.get("outcome_description") or ""),
    ]
    return " ".join(p for p in parts if p).strip()


def _cosine(a: list[float], b: list[float]) -> float:
    # both already L2-normalized by the encoder, so dot product = cosine
    return sum(x * y for x, y in zip(a, b, strict=True))


@dataclass
class InMemoryIndex:
    venue: str
    markets: list[dict] = field(default_factory=list)
    vectors: list[list[float]] = field(default_factory=list)

    def search(self, q_vec: list[float], k: int) -> list[tuple[dict, float]]:
        scored = [(m, _cosine(q_vec, v)) for m, v in zip(self.markets, self.vectors, strict=True)]
        scored.sort(key=lambda x: -x[1])
        return scored[:k]


_IN_MEMORY_INDEXES: dict[str, InMemoryIndex] = {}


def index_venue(venue: str, markets: list[dict], *, collection_suffix: str = "") -> int:
    """Build (or rebuild) the cross-venue search index for `venue`.

    Returns the number of markets indexed. Safe to call repeatedly; reindexes fully.
    The fallback in-memory path stores markets sorted by external_id so it's deterministic
    across runs (helps the eval harness reproduce identical candidate sets).
    """
    markets = sorted(markers_with_text(markets), key=lambda x: str(x.get("external_id", "")))
    texts = [_market_text(m) for m in markets]
    vecs = embed_batch(texts)
    q = _qdrant()
    if q is None:
        idx = InMemoryIndex(venue=venue, markets=markets, vectors=vecs)
        _IN_MEMORY_INDEXES[venue] = idx
        return len(markets)
    # TODO: when qdrant is up, persist into a per-venue collection
    # using the embedded vector + payload (external_id, question, rules_text, expiry).
    # For Phase 1 we punt — the universe is small enough to brute force.
    log.warning("Qdrant present but persistence layer not wired; falling back to in-memory.")
    idx = InMemoryIndex(venue=venue, markets=markets, vectors=vecs)
    _IN_MEMORY_INDEXES[venue] = idx
    return len(markets)


def markers_with_text(markets: Iterable[dict]) -> list[dict]:
    out = []
    for m in markets:
        if _market_text(m).strip():
            out.append(m)
    return out


def query(query_market: dict, target_venue: str, *, k: int = 10,
          expiry_window_days: float | None = 14.0) -> list[tuple[dict, float]]:
    """Return top-k candidates in `target_venue` for `query_market`.

    Filters out markets whose expiry differs by more than `expiry_window_days` from
    the query's expiry. Pass `expiry_window_days=None` to disable the filter (useful
    for cross-venue noise tests).
    """
    idx = _IN_MEMORY_INDEXES.get(target_venue)
    if idx is None:
        return []
    q_text = _market_text(query_market)
    q_vec = embed_batch([q_text])[0]
    raw = idx.search(q_vec, k=max(k * 4, 20))  # over-pull then expiry-filter
    q_expiry = _parse_iso(query_market.get("expiry"))
    out = []
    for cand, score in raw:
        if expiry_window_days is not None and q_expiry is not None:
            c_expiry = _parse_iso(cand.get("expiry"))
            if c_expiry is not None:
                if abs((c_expiry - q_expiry).total_seconds()) > expiry_window_days * 86400:
                    continue
        out.append((cand, score))
        if len(out) >= k:
            break
    return out


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(UTC)
    except (ValueError, TypeError):
        return None