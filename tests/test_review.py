import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dash.review as review


@pytest.fixture
def client(tmp_path, monkeypatch):
    # redirect data dirs to tmp so we don't touch the operator's real files
    import common
    monkeypatch.setattr(common, "MATCHED_DIR", tmp_path / "matched")
    monkeypatch.setattr(common, "PROCESSED_DIR", tmp_path / "processed")
    monkeypatch.setattr(review, "MATCHED_DIR", tmp_path / "matched")
    monkeypatch.setattr(review, "PROCESSED_DIR", tmp_path / "processed")
    monkeypatch.setattr(review, "APPROVED_CSV", tmp_path / "matched" / "approved.csv")
    (tmp_path / "matched").mkdir()
    (tmp_path / "processed").mkdir()
    # need to reload the template globals? they read at request time, so fine.
    return TestClient(review.app)


def _write_pending(tmp_path: Path, rows: list[dict]) -> None:
    (tmp_path / "matched" / "pending_99990101T000000Z.json").write_text(json.dumps(rows))


def test_root_redirects_to_pending(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/pending"


def test_pending_empty_renders(client):
    r = client.get("/pending")
    assert r.status_code == 200
    assert "no pending matches" in r.text
    assert "pending (0)" in r.text


def test_pending_renders_rows_with_grade_buttons(client, tmp_path):
    _write_pending(tmp_path, [{
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "query_question": "Q poly", "target_question": "Q hl",
        "rules_text_a": "R poly", "rules_text_b": "R hl",
        "grade": "Near", "encoder": "fallback-heuristic", "similarity": 0.5,
        "diffs": {"timing": "expires one day apart"},
    }])
    r = client.get("/pending")
    assert r.status_code == 200
    assert 'grade-Near' in r.text
    assert "Q poly" in r.text and "Q hl" in r.text
    assert 'name="grade" value="Near"' in r.text
    assert 'name="grade" value="Reject"' in r.text
    # diff tag surfaced
    assert "<span title=\"expires one day apart\">timing</span>" in r.text


def test_divergences_empty(client):
    r = client.get("/divergences")
    assert r.status_code == 200
    assert "no above-threshold divergences" in r.text


def test_alerts_empty(client):
    r = client.get("/alerts")
    assert r.status_code == 200
    assert "no rules-diff alerts" in r.text


def test_approve_endpoint_writes_csv(client):
    r = client.post("/approve", data={
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "encoder": "test", "similarity": 0.5,
        "grade": "Exact",
        "cluster_name": "btc-above-65k",
        "attribution_tag": "liquidity",
        "notes": "tight spread across venues",
    }, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/pending"

    # the CSV exists + has the row
    approved_path = Path(review.APPROVED_CSV)
    assert approved_path.exists()
    rows = list(csv.DictReader(approved_path.open()))
    assert len(rows) == 1
    assert rows[0]["grade"] == "Exact"
    assert rows[0]["cluster_name"] == "btc-above-65k"
    assert rows[0]["attribution_tag"] == "liquidity"
    assert rows[0]["query_external_id"] == "P1"
    assert rows[0]["target_external_id"] == "H1"


def test_approved_view_shows_history(client):
    # write an approval
    client.post("/approve", data={
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "grade": "Near", "cluster_name": "cluster-x",
    })
    r = client.get("/approved")
    assert r.status_code == 200
    assert "cluster-x" in r.text
    assert "approved (1)" in r.text


def test_pending_shows_approved_badge_after_review(client, tmp_path):
    _write_pending(tmp_path, [{
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "query_question": "Q poly", "target_question": "Q hl",
        "rules_text_a": "R", "rules_text_b": "R",
        "grade": "Near", "encoder": "fallback-heuristic", "similarity": 0.5,
        "diffs": {},
    }])
    client.post("/approve", data={
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "grade": "Near",
    })
    r = client.get("/pending")
    assert "approved-row" in r.text
    assert "approved (1)" in r.text


def test_counts_reflect_state(client, tmp_path):
    _write_pending(tmp_path, [{
        "query_venue": "polymarket", "query_external_id": "P1",
        "target_venue": "hyperliquid", "target_external_id": "H1",
        "query_question": "Q", "target_question": "Q",
        "rules_text_a": "R", "rules_text_b": "R",
        "grade": "Near", "encoder": "test", "similarity": 0.5,
        "diffs": {},
    }])
    r = client.get("/pending")
    assert "pending (1)" in r.text
    assert "divergences (0)" in r.text
    assert "alerts (0)" in r.text
    assert "approved (0)" in r.text