import json
from pathlib import Path


def _synthesize(resolved_tmp: Path, altered_idx: list[int], marker: str) -> tuple[Path, Path]:
    """Write a pair of market dumps at future timestamps so detection picks them up."""
    src = sorted(Path("data/raw").glob("poly_markets_2026072*.json"))[-1]
    rows = json.loads(src.read_text())
    pre_path = resolved_tmp / "data" / "raw" / "poly_markets_99990101T000000Z.json"
    post_path = resolved_tmp / "data" / "raw" / "poly_markets_99990101T000001Z.json"
    # NOTE: detection reads from the real RAW_DIR; we monkey-patch the module to point
    # at the tmp dir so we don't touch the operator's real data/raw/ contents.
    pre_path.parent.mkdir(parents=True, exist_ok=True)
    pre_path.write_text(json.dumps(rows))
    import copy
    rows2 = copy.deepcopy(rows)
    for i in altered_idx:
        rows2[i]["rules_text"] = (rows2[i].get("rules_text") or "") + f" {marker}"
    post_path.write_text(json.dumps(rows2))
    return pre_path, post_path


def test_detect_offline_changes_smoke(monkeypatch, tmp_path):
    # redirect RAW_DIR + PROCESSED_DIR to tmp for isolation
    import common
    import match.rules_alert as ra
    monkeypatch.setattr(common, "RAW_DIR", tmp_path / "data" / "raw")
    monkeypatch.setattr(common, "PROCESSED_DIR", tmp_path / "data" / "processed")
    monkeypatch.setattr(ra, "RAW_DIR", tmp_path / "data" / "raw")
    monkeypatch.setattr(ra, "PROCESSED_DIR", tmp_path / "data" / "processed")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "processed").mkdir(parents=True)

    src = sorted(Path("data/raw").glob("poly_markets_2026072*.json"))[-1]
    rows = json.loads(src.read_text())

    import copy
    rows2 = copy.deepcopy(rows)
    rows2[0]["rules_text"] = (rows2[0].get("rules_text") or "") + " AMENDED"
    rows2[0]["question"] = (rows2[0].get("question") or "") + " AMENDED-Q"
    (tmp_path / "data" / "raw" / "poly_markets_99990101T000000Z.json").write_text(json.dumps(rows))
    (tmp_path / "data" / "raw" / "poly_markets_99990101T000001Z.json").write_text(json.dumps(rows2))

    alerts = ra.detect_offline_changes(["polymarket"])
    assert len(alerts) == 1
    assert alerts[0].venue == "polymarket"
    assert "AMENDED-Q" in alerts[0].question

    out = ra.write_offline_alerts(alerts)
    assert out is not None and out.exists()


def test_detect_offline_changes_no_prior_dump_is_empty(monkeypatch, tmp_path):
    import common
    import match.rules_alert as ra
    monkeypatch.setattr(common, "RAW_DIR", tmp_path / "data" / "raw")
    monkeypatch.setattr(common, "PROCESSED_DIR", tmp_path / "data" / "processed")
    monkeypatch.setattr(ra, "RAW_DIR", tmp_path / "data" / "raw")
    monkeypatch.setattr(ra, "PROCESSED_DIR", tmp_path / "data" / "processed")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "processed").mkdir(parents=True)

    src = sorted(Path("data/raw").glob("poly_markets_2026072*.json"))[-1]
    rows = json.loads(src.read_text())
    (tmp_path / "data" / "raw" / "poly_markets_99990101T000000Z.json").write_text(json.dumps(rows))

    alerts = ra.detect_offline_changes(["polymarket"])
    assert alerts == []