"""HTTP helpers with retry + a small CSV/JSON writer for one-shot pulls."""
from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from common import RAW_DIR, get_logger

log = get_logger("ingest.common")

TIMEOUT = httpx.Timeout(30.0, connect=10.0)


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, min=1, max=10), reraise=True)
def get(client: httpx.Client, url: str, **kwargs: Any) -> Any:
    r = client.get(url, timeout=TIMEOUT, **kwargs)
    r.raise_for_status()
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, min=1, max=10), reraise=True)
def post(client: httpx.Client, url: str, **kwargs: Any) -> Any:
    r = client.post(url, timeout=TIMEOUT, **kwargs)
    r.raise_for_status()
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text


def stamp(path: Path) -> Path:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return path.with_name(f"{path.stem}_{ts}{path.suffix}")


def write_json_rows(rows: list[dict], name: str) -> Path:
    out = stamp(RAW_DIR / f"{name}.json")
    with out.open("w") as f:
        json.dump(rows, f, indent=2, default=str)
    log.info("wrote %d rows to %s", len(rows), out)
    return out


def write_csv(rows: list[dict], path: Path, cols: list[str] | None = None) -> Path:
    if not rows:
        with path.open("w"):
            pass
        return path
    if cols is None:
        cols = list(rows[0].keys())
    with stamp(path).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path