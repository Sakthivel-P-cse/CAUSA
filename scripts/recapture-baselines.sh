#!/usr/bin/env bash
# recapture-baselines.sh — capture baselines for an operator-confirmed clean window.
# Requires: Kind demo up, port-forwards (Prom :9090, Tempo :3200, Loki :3100, PG :15432).
# After helm changes to Prometheus/Alertmanager rules, restart those pods so rules reload.
#
# Usage:
#   WINDOW_MIN=30 ./scripts/recapture-baselines.sh --confirm-clean-window
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WINDOW_MIN="${WINDOW_MIN:-60}"
ID="${ROOT}/incident-detection"

log() { printf '==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ "$#" == 1 && "$1" == --confirm-clean-window ]] ||
  die "Disable all fault injections and verify a healthy ${WINDOW_MIN}-minute window before passing --confirm-clean-window."

export PGHOST="${PGHOST:-127.0.0.1}"
export PGPORT="${PGPORT:-15432}"
export PGDATABASE="${PGDATABASE:-causa}"
export PGUSER="${PGUSER:-causa}"
export PGPASSWORD="${PGPASSWORD:-causa}"

cd "$ID"
# shellcheck disable=SC1091
[[ -f .venv/bin/activate ]] && source .venv/bin/activate

log "Capturing ${WINDOW_MIN}-min operator-confirmed baselines → baselines/otel-demo.json (+ DB)"
PYTHONPATH=. python -m testbed.harness.capture_baseline \
  --namespace otel-demo \
  --window-minutes "$WINDOW_MIN" \
  --out baselines/otel-demo.json \
  --write-db \
  --prometheus-url http://127.0.0.1:9090 \
  --tempo-url http://127.0.0.1:3200 \
  --loki-url http://127.0.0.1:3100

log "Done. Re-check chaos flags are still off before injecting faults."
log "If you changed Prometheus alert rules, helm upgrade / restart prometheus+alertmanager."
