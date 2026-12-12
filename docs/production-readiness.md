# Production readiness gates

Causa must remain proposal-only until all gates below are satisfied.

## RCA evidence

- A versioned labeled corpus covers every supported fault class, alert family
  and representative topology.
- Training, calibration and holdout incidents are disjoint.
- Each automatically remediable action has at least 30 calibration incidents;
  larger and balanced samples are strongly preferred.
- Holdout reports publish top-1, top-3, mean reciprocal rank, abstention
  precision/recall, expected calibration error and time-to-diagnosis.
- Baseline, dataset, weights, calibration and code commit are versioned as one
  release unit.

The runtime ties an automatic plan to the artifact that scored its report.
Automatic execution requires matching artifacts and a valid map on Stage-2 and
the worker, `CAUSA_REMEDIATION_AUTO_APPLY=1` on both, and an effective
`CAUSA_MIN_APPROVALS` of one. Use the same approval and action policy settings
for Stage-2, the dashboard and the worker. The controlled `local-kind` demo
has its own explicit uncalibrated configuration.

## Operational gates

- Dashboard and trigger endpoints are restricted to trusted networks by ingress,
  firewall or service-mesh policy.
- Remediation uses the dedicated database role and Kubernetes service account.
- Images are referenced by immutable release tag or digest.
- Readiness checks verify required persistence.
- Backup/restore and two-worker lease-expiry drills pass.
- A canary failure proves that rollback failure is surfaced rather than
  reported as success.

The remediation worker requires SLO data scoped to the approved target's
cluster and namespace. For shared telemetry, publish
`k8s_cluster_name` and `k8s_namespace_name` on the span metrics. For a
Prometheus endpoint dedicated to one cluster and namespace, set
`REMEDIATION_PROMETHEUS_SCOPE=<cluster>/<namespace>` on the worker after
verifying that tenancy.

## Corpus workflow

Scheduled baseline replacement is disabled by default. For the local demo,
verify a healthy window with fault injection off and run
`WINDOW_MIN=30 ./scripts/recapture-baselines.sh --confirm-clean-window`.
Database capture rejects windows that overlap recorded incidents.

Run clean baselines with every chaos flag disabled, execute each scenario
multiple times across different loads and topologies, capture operator-confirmed
ground truth with labeler, verification time and topology provenance, then
export the joined rows using the [testbed workflow](../incident-detection/testbed/README.md)
and build the model artifact.

```sh
python -m eval.corpus_pipeline \
  --input eval/corpus/labeled-incidents.jsonl \
  --out eval/artifacts/fit_result.json
```

The command marks a model artifact `artifact_ready` only when every
fault/alert/topology stratum meets the configured usable-case thresholds
and the fitted weights and calibration pass the runtime validators.
The defaults are 30 calibration and 10 holdout examples per stratum.
This marker covers model artifact checks. The operational and holdout
evidence listed above still governs production deployment.
Never hand-edit fitted weights or calibration mappings.

Run the Postgres concurrency drill with
`scripts/drill-remediation-leases.sh`. It uses two database sessions to verify
`SKIP LOCKED`, forced-expiry takeover and stale-owner rejection, and removes
its uniquely named synthetic row on exit.
