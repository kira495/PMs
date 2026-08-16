"""Eval harness for the matching engine.

Reads the hand-labeled ground-truth CSV (`data/matched/template.csv`) and the
engine's pending-matches JSON, then computes:

  - cluster coverage: how many ground-truth cluster members the engine surfaced
  - per-grade precision/recall: how the proposed_grade aligns with the manual
    equivalence_grade for matched pairs
  - confusion matrix: Exact|Near|Correlated × hand Exact/Near/Correlated

The harness is unit-testable on synthetic inputs (see `tests/test_match_eval`).

If the ground-truth CSV is empty of external_ids (just cluster seeds), the harness
reports cluster-coverage counts only. As the operator hand-fills external_ids,
precision/recall numbers start to populate.
"""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from common import MATCHED_DIR, get_logger

log = get_logger("match.eval")

GRADING_CONFUSION: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))


@dataclass
class EvalReport:
    cluster_rows: int
    pending_rows: int
    cluster_coverage: dict[str, int]   # cluster_id -> how many members the engine found
    grade_confusion: dict[str, dict[str, int]]   # ground_truth -> predicted -> count
    precision_exact: float
    recall_exact: float
    precision_near_or_exact: float
    recall_near_or_exact: float
    encoder: str


def load_truth(csv_path: Path) -> list[dict]:
    rows = []
    with csv_path.open() as f:
        for r in csv.DictReader(f):
            if not r.get("external_id"):
                continue
            rows.append(r)
    return rows


def load_pending(pending_path: Path) -> list[dict]:
    with pending_path.open() as f:
        return json.load(f)


def _pair_key(a_venue: str, a_id: str, b_venue: str, b_id: str) -> tuple[str, str]:
    return tuple(sorted([f"{a_venue}:{a_id}", f"{b_venue}:{b_id}"]))  # type: ignore


def evaluate(truth_csv: Path = MATCHED_DIR / "template.csv",
             pending: list[dict] | Path | None = None) -> EvalReport:
    truth_rows = load_truth(truth_csv)
    if pending is None:
        files = sorted(MATCHED_DIR.glob("pending_*.json"))
        if not files:
            raise FileNotFoundError("no pending_*.json — run `python -m match.engine` first")
        pending = load_pending(files[-1])
    pending_rows = pending if isinstance(pending, list) else load_pending(pending)

    # group truth by cluster_id -> set of (venue, external_id)
    truth_by_cluster: dict[str, set[tuple[str, str]]] = defaultdict(set)
    truth_grade_by_pair: dict[tuple, str] = {}
    for r in truth_rows:
        cluster_id = r["cluster_id"]
        member_key = (r["venue"], str(r["external_id"]))
        truth_by_cluster[cluster_id].add(member_key)
        truth_grade_by_pair[(cluster_id, member_key)] = r.get("equivalence_grade", "")
        truth_grade_by_pair[(cluster_id, ("__cluster_grade__",))] = r.get("equivalence_grade", "")

    # for each pending pair, find the cluster it would map to (any cluster_id where
    # both sides have members). Score grading against that cluster's equivalent grade.
    cluster_coverage: dict[str, int] = defaultdict(int)
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    exact_tp = exact_fp = exact_fn = 0
    near_or_exact_tp = near_or_exact_fp = near_or_exact_fn = 0
    encoders = Counter()

    for p in pending_rows:
        encodings = (p.get("encoder", "unknown"),)
        encoders[encodings[0]] += 1
        a_key = (p["query_venue"], str(p["query_external_id"]))
        b_key = (p["target_venue"], str(p["target_external_id"]))
        pred = p["grade"]
        # find best cluster match (one where both sides are members)
        chosen: str | None = None
        for cid, members in truth_by_cluster.items():
            if a_key in members and b_key in members:
                chosen = cid
                break
        if chosen is not None:
            cluster_coverage[chosen] += 1
            gt = truth_grade_by_pair.get((chosen, ("__cluster_grade__",)), "Near")
            confusion[gt][pred] += 1
            if pred == "Exact" and gt == "Exact":
                exact_tp += 1
            elif pred == "Exact":
                exact_fp += 1
            elif gt == "Exact":
                exact_fn += 1
            if pred in ("Exact", "Near") and gt in ("Exact", "Near"):
                near_or_exact_tp += 1
            elif pred in ("Exact", "Near"):
                near_or_exact_fp += 1
            elif gt in ("Exact", "Near"):
                near_or_exact_fn += 1
        else:
            # carrelations / unreviewed — counts as false-positive if pred != Correlated
            if pred == "Exact":
                exact_fp += 1
            if pred in ("Exact", "Near"):
                near_or_exact_fp += 1
            confusion["(unclustered)"][pred] += 1

    precision_exact = exact_tp / (exact_tp + exact_fp) if (exact_tp + exact_fp) else 0.0
    recall_exact = exact_tp / (exact_tp + exact_fn) if (exact_tp + exact_fn) else 0.0
    precision_no = near_or_exact_tp / (near_or_exact_tp + near_or_exact_fp) if (
        near_or_exact_tp + near_or_exact_fp) else 0.0
    recall_no = near_or_exact_tp / (near_or_exact_tp + near_or_exact_fn) if (
        near_or_exact_tp + near_or_exact_fn) else 0.0

    return EvalReport(
        cluster_rows=len(truth_rows),
        pending_rows=len(pending_rows),
        cluster_coverage=dict(cluster_coverage),
        grade_confusion={k: dict(v) for k, v in confusion.items()},
        precision_exact=round(precision_exact, 4),
        recall_exact=round(recall_exact, 4),
        precision_near_or_exact=round(precision_no, 4),
        recall_near_or_exact=round(recall_no, 4),
        encoder=encoders.most_common(1)[0][0] if encoders else "unknown",
    )


def main() -> None:
    r = evaluate()
    print("Eval report")
    print("  truth rows:", r.cluster_rows)
    print("  pending pairs:", r.pending_rows)
    print("  encoder used:", r.encoder)
    print("  cluster coverage:", r.cluster_coverage)
    print("  grade confusion:")
    for gt, preds in sorted(r.grade_confusion.items()):
        print(f"    truth={gt!r:18} preds={dict(preds)}")
    print(f"  Exact  precision={r.precision_exact} recall={r.recall_exact}")
    print(f"  ≥Near  precision={r.precision_near_or_exact} recall={r.recall_near_or_exact}")


if __name__ == "__main__":
    main()