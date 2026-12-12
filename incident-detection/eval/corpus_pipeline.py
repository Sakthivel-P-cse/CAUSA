"""Build a versioned RCA model release from operator-confirmed labels.

The command fails closed when coverage is insufficient. It never treats
unlabelled reports, fixture incidents, or a training-set calibration score as
production evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

from contracts import RankedResult, RootCauseCandidate, Weights
from eval.calibration import evaluate_calibration, fit_calibration
from eval.fit_from_live import fit_from_rows
from eval.metrics import compute_metrics
from runtime.scoring_artifact import artifact_calibration, artifact_weights

SPLIT_VERSION = "rca-run-grouped-v2"


def _canonical(rows: Sequence[dict[str, Any]]) -> bytes:
    ordered = sorted(rows, key=lambda row: str(row.get("incident_id") or ""))
    return json.dumps(
        ordered, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


def dataset_sha256(rows: Sequence[dict[str, Any]]) -> str:
    return hashlib.sha256(_canonical(rows)).hexdigest()


def _run_key(row: dict[str, Any]) -> str:
    if row.get("run_id"):
        return str(row["run_id"])
    if row.get("inject_start") and row.get("inject_end"):
        return "|".join(
            str(row.get(field) or "")
            for field in ("scenario", "topology_id", "inject_start", "inject_end")
        )
    return str(row["incident_id"])


def _stratum(row: dict[str, Any]) -> str:
    fields = (
        row.get("fault_class") or "unknown-fault",
        row.get("alert_name") or "unknown-alert",
        row.get("topology_id") or "unknown-topology",
    )
    return "|".join(str(value) for value in fields)


def validate_rows(rows: Sequence[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        incident_id = str(row.get("incident_id") or "")
        if not incident_id:
            errors.append(f"row {index}: missing incident_id")
        elif incident_id in seen:
            errors.append(f"row {index}: duplicate incident_id {incident_id}")
        seen.add(incident_id)
        for field in ("true_root_node", "fault_class", "alert_name", "topology_id"):
            if not row.get(field):
                errors.append(f"{incident_id or index}: missing {field}")
        candidates = row.get("origin_candidates")
        if not isinstance(candidates, list) or not candidates:
            errors.append(f"{incident_id or index}: missing origin_candidates")
        elif _ranked(row, Weights()) is None:
            errors.append(f"{incident_id or index}: unusable ranking evidence")
        if not row.get("labeler") or not row.get("verified_at"):
            errors.append(
                f"{incident_id or index}: label provenance requires labeler and verified_at"
            )
    return errors


def split_rows(
    rows: Sequence[dict[str, Any]],
    *,
    train_ratio: float = 0.6,
    calibration_ratio: float = 0.2,
    seed: str = "causa-rca-v1",
) -> dict[str, list[dict[str, Any]]]:
    if train_ratio <= 0 or calibration_ratio <= 0:
        raise ValueError("train and calibration ratios must be positive")
    if train_ratio + calibration_ratio >= 1:
        raise ValueError("a non-empty holdout ratio is required")
    runs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        runs[_run_key(row)].append(row)
    result = {"train": [], "calibration": [], "holdout": []}
    ordered_runs = sorted(runs, key=lambda key: (hashlib.sha256(f"{seed}:{key}".encode()).hexdigest(), key))
    n_train = math.floor(len(rows) * train_ratio)
    n_cal = math.floor(len(rows) * calibration_ratio)
    offset = 0
    for key in ordered_runs:
        members = runs[key]
        midpoint = offset + len(members) / 2
        offset += len(members)
        if midpoint < n_train:
            bucket = "train"
        elif midpoint < n_train + n_cal:
            bucket = "calibration"
        else:
            bucket = "holdout"
        result[bucket].extend(sorted(members, key=lambda row: str(row["incident_id"])))
    return result


def coverage_audit(
    splits: dict[str, list[dict[str, Any]]],
    *,
    min_calibration_per_stratum: int = 30,
    min_holdout_per_stratum: int = 10,
) -> dict[str, Any]:
    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"train": 0, "calibration": 0, "holdout": 0}
    )
    for split, rows in splits.items():
        for row in rows:
            stratum = counts[_stratum(row)]
            if _ranked(row, Weights()) is not None:
                stratum[split] += 1
    failures: list[str] = []
    for key, value in sorted(counts.items()):
        if value["calibration"] < min_calibration_per_stratum:
            failures.append(
                f"{key}: calibration n={value['calibration']} "
                f"< {min_calibration_per_stratum}"
            )
        if value["holdout"] < min_holdout_per_stratum:
            failures.append(
                f"{key}: holdout n={value['holdout']} < {min_holdout_per_stratum}"
            )
    return {"counts": dict(counts), "failures": failures, "passed": not failures}


def _ranked(
    row: dict[str, Any],
    weights: Weights,
) -> tuple[RankedResult, str] | None:
    true_root = str(row.get("true_root_node") or "")
    raw = row.get("origin_candidates")
    if not true_root or not isinstance(raw, list):
        return None
    by_id = {
        str(candidate.get("node_id")): candidate
        for candidate in raw
        if isinstance(candidate, dict) and candidate.get("node_id")
    }
    parsed: list[RootCauseCandidate] = []
    if len(by_id) != len(raw):
        return None
    for node_id, candidate_data in by_id.items():
        try:
            raw_signals = candidate_data["signals"]
            if not all(math.isfinite(float(raw_signals[key])) for key in ("T", "D", "P")):
                return None
            candidate = RootCauseCandidate.from_dict(candidate_data)
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
            return None
        signals = candidate.signals
        candidate.score = (
            weights.w_T * signals.T
            + weights.w_D * signals.D
            + weights.w_P * signals.P
        )
        parsed.append(candidate)
    if not parsed:
        return None
    parsed.sort(key=lambda candidate: (-candidate.score, candidate.node_id))
    return (
        RankedResult(candidates=parsed, incident_id=str(row["incident_id"])),
        true_root,
    )


def build_release(
    rows: Sequence[dict[str, Any]],
    *,
    min_calibration_per_stratum: int = 30,
    min_holdout_per_stratum: int = 10,
) -> dict[str, Any]:
    errors = validate_rows(rows)
    splits = split_rows([row for row in rows if row.get("incident_id")])
    audit = coverage_audit(
        splits,
        min_calibration_per_stratum=min_calibration_per_stratum,
        min_holdout_per_stratum=min_holdout_per_stratum,
    )
    if errors or not audit["passed"]:
        return {
            "artifact_ready": False,
            "dataset_sha256": dataset_sha256(rows),
            "n": len(rows),
            "validation_errors": errors,
            "coverage": audit,
        }

    fitted = fit_from_rows(splits["train"])
    weights = Weights(**fitted["best_weights"])
    calibration_cases = [
        case for row in splits["calibration"] if (case := _ranked(row, weights))
    ]
    holdout_cases = [
        case for row in splits["holdout"] if (case := _ranked(row, weights))
    ]
    calibration = fit_calibration(calibration_cases)
    holdout_calibration = evaluate_calibration(holdout_cases, calibration)
    ranking = compute_metrics(
        [
            (
                truth,
                result.ranked_node_ids(),
                [candidate.node_id for candidate in result.candidates],
                _stratum(row),
            )
            for row in splits["holdout"]
            if (case := _ranked(row, weights))
            for result, truth in [case]
        ]
    )
    calibration_dict = calibration.to_dict()
    calibration_dict["n"] = len(calibration_cases)
    blockers: list[str] = []
    if artifact_calibration({"calibration": calibration_dict}) is None:
        blockers.append("calibration mapping does not meet the runtime scoring contract")
    if artifact_weights(fitted) is None:
        blockers.append("fitted weights do not meet the runtime scoring contract")
    holdout_top1 = float(ranking.to_dict().get("top1") or 0.0)
    min_top1 = float(os.getenv("CAUSA_RELEASE_MIN_TOP1", "0"))
    if holdout_top1 < min_top1:
        blockers.append(f"holdout top1 {holdout_top1:.3f} is below CAUSA_RELEASE_MIN_TOP1={min_top1}")
    max_ece = float(os.getenv("CAUSA_RELEASE_MAX_ECE", "1"))
    if holdout_calibration.ece > max_ece:
        blockers.append(f"holdout ECE {holdout_calibration.ece:.3f} exceeds CAUSA_RELEASE_MAX_ECE={max_ece}")
    return {
        "artifact_ready": not blockers,
        "production_readiness": "requires separate operational and holdout evidence",
        "release_blockers": blockers,
        "split_version": SPLIT_VERSION,
        "dataset_sha256": dataset_sha256(rows),
        "n": len(rows),
        "split_counts": {key: len(value) for key, value in splits.items()},
        "split_incident_ids": {
            key: [str(row["incident_id"]) for row in value]
            for key, value in splits.items()
        },
        "coverage": audit,
        "best_weights": fitted["best_weights"],
        "training_top1": fitted.get("best_top1"),
        "calibration": calibration_dict,
        "holdout": {
            "ranking": ranking.to_dict(),
            "calibration_ece": holdout_calibration.ece,
            "calibration_bins": holdout_calibration.to_dict()["bins"],
            "abstention_precision": None,
            "abstention_note": (
                "not reported until abstention decisions and adjudicated "
                "abstention labels are stored in the corpus"
            ),
        },
    }


def _load(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    value = json.loads(text)
    if not isinstance(value, list):
        raise ValueError("corpus JSON must be a list")
    return [row for row in value if isinstance(row, dict)]


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a gated RCA model release")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--min-calibration-per-stratum", type=int, default=30)
    parser.add_argument("--min-holdout-per-stratum", type=int, default=10)
    args = parser.parse_args(list(argv) if argv is not None else None)
    rows = _load(args.input)
    release = build_release(
        rows,
        min_calibration_per_stratum=args.min_calibration_per_stratum,
        min_holdout_per_stratum=args.min_holdout_per_stratum,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(release, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"artifact_ready": release["artifact_ready"], "n": len(rows)}))
    return 0 if release["artifact_ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
