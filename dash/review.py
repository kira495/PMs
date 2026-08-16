"""Review UI — dead-simple internal page for match approval.

The single highest-leverage operator workflow in the product. Four tabs:

  pending     — cross-venue match pairs awaiting review, side-by-side,
                one-click grade (Exact/Near/Correlated/Reject)
  divergences — above-threshold divergences (post persistence filter)
                with attribution tag + fair_prob per side
  alerts      — rules-diff alerts (the "rules just changed" feed)
  approved    — audit log of every operator decision

Approving a pending pair writes a row to `data/matched/approved.csv` (append-only).
Rejecting also writes an audit row so we can measure false-positive rejection rates.

Dark terminal aesthetic by design — every screenshot is an ad.

Run:
    PYTHONPATH=/home/rahul/PMs .venv/bin/uvicorn dash.review:app --reload --port 8787
"""
from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from common import MATCHED_DIR, PROCESSED_DIR, get_logger

log = get_logger("dash.review")

_BASE = Path(__file__).resolve().parent
_TEMPLATES = Jinja2Templates(directory=str(_BASE / "templates"))
_TEMPLATES.env.globals["approved_key"] = lambda p: _key(
    p["query_venue"], p["query_external_id"],
    p["target_venue"], p["target_external_id"],
)

APPROVED_CSV = MATCHED_DIR / "approved.csv"
APPROVED_HEADER = [
    "approved_at", "query_venue", "query_external_id",
    "target_venue", "target_external_id",
    "grade", "cluster_name", "attribution_tag", "notes",
]

app = FastAPI(title="The Probability Layer — review")
app.mount("/static", StaticFiles(directory=str(_BASE / "static")), name="static")


# ----- IO -------------------------------------------------------------------


def _latest(path_glob: str, base: Path) -> Path | None:
    files = sorted(base.glob(path_glob))
    return files[-1] if files else None


def load_pending() -> list[dict]:
    p = _latest("pending_*.json", MATCHED_DIR)
    return json.loads(p.read_text()) if p else []


def load_divergences() -> list[dict]:
    p = _latest("divergences_*.json", PROCESSED_DIR)
    return json.loads(p.read_text()) if p else []


def load_alerts() -> list[dict]:
    p = _latest("rules_diff_*.json", PROCESSED_DIR)
    return json.loads(p.read_text()) if p else []


def load_approved() -> list[dict]:
    if not APPROVED_CSV.exists():
        return []
    with APPROVED_CSV.open() as f:
        return list(csv.DictReader(f))


def _key(query_venue: str, query_external_id: str,
         target_venue: str, target_external_id: str) -> tuple[str, str]:
    return tuple(sorted([  # type: ignore[return-value]
        f"{query_venue}:{query_external_id}",
        f"{target_venue}:{target_external_id}",
    ]))


def approved_keys_set() -> set[tuple[str, str]]:
    return {
        _key(r["query_venue"], r["query_external_id"],
             r["target_venue"], r["target_external_id"])
        for r in load_approved()
    }


def write_approval(*, query_venue: str, query_external_id: str,
                   target_venue: str, target_external_id: str,
                   grade: str, cluster_name: str = "",
                   attribution_tag: str = "", notes: str = "") -> None:
    if not APPROVED_CSV.exists():
        with APPROVED_CSV.open("w", newline="") as f:
            csv.DictWriter(f, fieldnames=APPROVED_HEADER).writeheader()
    row = {
        "approved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "query_venue": query_venue,
        "query_external_id": query_external_id,
        "target_venue": target_venue,
        "target_external_id": target_external_id,
        "grade": grade,
        "cluster_name": cluster_name,
        "attribution_tag": attribution_tag,
        "notes": notes,
    }
    with APPROVED_CSV.open("a", newline="") as f:
        csv.DictWriter(f, fieldnames=APPROVED_HEADER,
                       extrasaction="ignore").writerow(row)


def _counts() -> dict[str, int]:
    return {
        "pending": len(load_pending()),
        "divergences": len(load_divergences()),
        "alerts": len(load_alerts()),
        "approved": len(load_approved()),
    }


def _meta() -> str:
    p = _latest("pending_*.json", MATCHED_DIR)
    return f"pending source: {p.name}" if p else "no pending matches yet"


# ----- routes ---------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def root():
    return RedirectResponse(url="/pending", status_code=302)


@app.get("/pending", response_class=HTMLResponse)
def pending_view(request: Request):
    return _TEMPLATES.TemplateResponse(
        request, "pending.html",
        {
            "tab": "pending",
            "rows": load_pending(),
            "approved_keys": approved_keys_set(),
            "counts": _counts(),
            "meta": _meta(),
        },
    )


@app.get("/divergences", response_class=HTMLResponse)
def divergences_view(request: Request):
    return _TEMPLATES.TemplateResponse(
        request, "divergences.html",
        {
            "tab": "divergences",
            "rows": load_divergences(),
            "persistence_required": 3,
            "counts": _counts(),
            "meta": _meta(),
        },
    )


@app.get("/alerts", response_class=HTMLResponse)
def alerts_view(request: Request):
    return _TEMPLATES.TemplateResponse(
        request, "alerts.html",
        {
            "tab": "alerts",
            "rows": load_alerts(),
            "counts": _counts(),
            "meta": _meta(),
        },
    )


@app.get("/approved", response_class=HTMLResponse)
def approved_view(request: Request):
    return _TEMPLATES.TemplateResponse(
        request, "approved.html",
        {
            "tab": "approved",
            "rows": load_approved(),
            "counts": _counts(),
            "meta": _meta(),
        },
    )


@app.post("/approve")
def approve_handler(
    query_venue: str = Form(...),
    query_external_id: str = Form(...),
    target_venue: str = Form(...),
    target_external_id: str = Form(...),
    encoder: str = Form(""),
    similarity: float = Form(0.0),
    grade: str = Form(...),
    cluster_name: str = Form(""),
    attribution_tag: str = Form(""),
    notes: str = Form(""),
):
    write_approval(
        query_venue=query_venue, query_external_id=query_external_id,
        target_venue=target_venue, target_external_id=target_external_id,
        grade=grade, cluster_name=cluster_name,
        attribution_tag=attribution_tag, notes=notes,
    )
    log.info("approved %s:%s × %s:%s -> %s (cluster=%s attr=%s)",
             query_venue, query_external_id,
             target_venue, target_external_id,
             grade, cluster_name or "(none)", attribution_tag or "(none)")
    return RedirectResponse(url="/pending", status_code=303)