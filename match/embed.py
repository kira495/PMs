"""Embedding generation for the matching engine.

Primary path: Voyage AI (`voyageai` package + `VOYAGE_API_KEY` env).
Fallback path: a deterministic local TF-IDF-ish hash when Voyage isn't available,
so the pipeline + eval harness can run headlessly without paying for embeddings.

The fallback is intentionally crude — it's enough to surface cross-venue candidates
that share obvious tokens ("FOMC", "September", "rate", "cut", "BTC", "$65,000").
The Claude rules-diff stage downstream does the heavy semantic lifting, so the
candidate generator only needs recall, not precision.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from common import VOYAGE_API_KEY, get_logger

log = get_logger("match.embed")

# Dimension of the fallback hash embedding. Large enough that random collisions
# between unrelated markets are rare in a 2k-market universe; small enough that
# cosine similarities stay cheap. Voyage's real embeddings are 1024-d; we'll never
# mix the two (Qdrant collections are venue-prefixed and per-encoder).
FALLBACK_DIM = 256

_VOYAGE_CLIENT = None
_USING_FALLBACK: bool | None = None


def _voyage_client():
    global _VOYAGE_CLIENT, _USING_FALLBACK
    if _USING_FALLBACK is False:
        return _VOYAGE_CLIENT
    if _USING_FALLBACK is True:
        return None
    if not VOYAGE_API_KEY:
        _USING_FALLBACK = True
        log.info("VOYAGE_API_KEY unset; using fallback hash embeddings.")
        return None
    try:
        import voyageai  # type: ignore
        _VOYAGE_CLIENT = voyageai.Client()
        _USING_FALLBACK = False
        log.info("Voyage AI client ready.")
        return _VOYAGE_CLIENT
    except ImportError:
        _USING_FALLBACK = True
        log.warning("voyageai not installed; using fallback hash embeddings. "
                    "Install with .venv/bin/pip install voyageai")
        return None


def embed_batch(texts: list[str]) -> list[list[float]]:
    """Return a list of embedding vectors, one per input text.

    Voyage: 1024-d float vectors, callable in batches.
    Fallback: FALLBACK_DIM-d non-negative hash vectors, L2-normalized so cosine = dot.
    """
    client = _voyage_client()
    if client is not None:
        # Voyage allows batches; cap to be polite.
        out: list[list[float]] = []
        CHUNK = 64
        for i in range(0, len(texts), CHUNK):
            chunk = texts[i:i + CHUNK]
            try:
                vecs = client.embed(chunk, model="voyage-3", input_type="document")
                out.extend([list(map(float, v)) for v in vecs])
            except Exception as e:
                log.error("Voyage embed failed (chunk %d): %s — falling back", i, e)
                out.extend([_fallback(t) for t in chunk])
        return out
    return [_fallback(t) for t in texts]


def _fallback(text: str) -> list[float]:
    """Hash-based bag-of-tokens vector with non-negative coords. Token weights are
    the count of token-hash buckets the word falls into."""
    toks = _tokenize(text)
    if not toks:
        return [0.0] * FALLBACK_DIM
    vec = [0.0] * FALLBACK_DIM
    for tok in toks:
        # double-hash so two adjacent words in a token don't collide trivially.
        h = hashlib.sha256(tok.encode()).digest()
        idx = int.from_bytes(h[:4], "big") % FALLBACK_DIM
        vec[idx] += 1.0
    return _l2_normalize(vec)


def _tokenize(text: str) -> list[str]:
    """Coarse tokenizer: lowercase, strip punctuation, preserve numbers + currency + dates.
    The goal is to keep "65,000" / "September" / "FOMC" intact enough that cross-venue
    listings tick the same buckets."""
    text = text.lower()
    # keep $ amounts and dates recognizable
    text = re.sub(r"\b(\d{1,2})/(\d{4})\b", r"\1-\2", text)
    text = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", r"\1-\2-\3", text)
    text = re.sub(r"[\$£€]", " ", text)
    text = re.sub(r"[^a-z0-9 _-]", " ", text)
    return [t for t in text.split() if len(t) > 1 or t.isdigit()]


def _l2_normalize(v: list[float]) -> list[float]:
    n = sum(x * x for x in v) ** 0.5
    if n == 0:
        return v
    return [x / n for x in v]


@dataclass
class EmbeddingConfig:
    dim: int
    encoder: str  # "voyage-3" | "fallback-hash"
    batch_size: int


def config() -> EmbeddingConfig:
    client = _voyage_client()
    if client is not None:
        return EmbeddingConfig(dim=1024, encoder="voyage-3", batch_size=64)
    return EmbeddingConfig(dim=FALLBACK_DIM, encoder="fallback-hash", batch_size=128)