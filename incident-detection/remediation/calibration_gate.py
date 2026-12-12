"""Release checks for the artifact used to score an automated plan."""

from __future__ import annotations

import os
from pathlib import Path

from runtime.scoring_artifact import (
    _artifact_path, _read_artifact, artifact_calibration, artifact_sha256, artifact_weights,
)


def automation_calibrated(path: Path | None = None, *, expected_sha256: str | None = None) -> bool:
    raw = _read_artifact(_artifact_path(path)) or {}
    try:
        if raw.get("artifact_ready") is not True:
            return False
        if raw.get("split_version") != "rca-run-grouped-v2":
            return False
        digest = str(raw.get("dataset_sha256") or "")
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return False
        calibration_n = int((raw.get("calibration") or {}).get("n") or 0)
        holdout_n = int(
            ((raw.get("holdout") or {}).get("ranking") or {}).get("n") or 0
        )
        minimum = max(30, int(os.getenv("CAUSA_AUTO_REMEDIATION_MIN_CALIBRATION_N", "30")))
        holdout_minimum = max(10, int(os.getenv("CAUSA_AUTO_REMEDIATION_MIN_HOLDOUT_N", "10")))
    except (AttributeError, OverflowError, TypeError, ValueError):
        return False
    return (
        calibration_n >= minimum
        and holdout_n >= holdout_minimum
        and artifact_weights(raw) is not None
        and artifact_calibration(raw) is not None
        and (expected_sha256 is None or artifact_sha256(raw) == expected_sha256)
    )
