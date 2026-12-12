# Security policy

## Supported use

Causa currently supports controlled development and evaluation deployments.
Production operators must keep automatic remediation disabled until the active
RCA model and calibration artifact meet the documented readiness gates.

## Required configuration

- a separate `causa_remediator` database role
- `CAUSA_REMEDIATION_AUTO_PROPOSE=0`
- `CAUSA_REMEDIATION_AUTO_APPLY=0`
- immutable container image tags or digests

Causa's dashboard API, Alertmanager webhook, ingest trigger and Stage-2 trigger
do not perform application-level authentication. Keep every service on a
trusted private network and do not expose their ports through a public ingress.
If a deployment needs untrusted network access, place an authenticating reverse
proxy or service mesh policy in front of it.

The production dashboard chart requires `env.CAUSA_TRUSTED_IDENTITY_HEADER`
and a ClusterIP service with ingress NetworkPolicy enabled. Set
`networkPolicy.allowedIngressNamespaces` to the dedicated proxy namespace.
Use a CNI that enforces NetworkPolicy, prevent direct access to the dashboard,
and configure the proxy to strip any client-supplied identity header and set it
from the authenticated session.

For local Kubernetes remediation, set `CONTEXT` or `KUBECTL_CONTEXT` to the
kubeconfig context to approve and execute against. In-cluster workers without
an explicit context use their mounted service account and identify that
cluster using `CAUSA_CLUSTER_NAME`.
Dependency rollback requires an exact, previously recorded Deployment revision
and current workload state. Review the revision's operational history before
approval. Argo Rollout recovery requires an operator.

Production startup intentionally fails when remediation Postgres persistence is
unavailable. The JSON remediation store is permitted only for explicit
single-process development via `CAUSA_REMEDIATION_ALLOW_FILE_STORE=1`.

Dashboard acknowledgment state also requires its schema/grants migration before
rollout. Preserve legacy state and use the checked import procedure in
[`docs/operator-state-upgrade.md`](docs/operator-state-upgrade.md).

## Reporting vulnerabilities

Report vulnerabilities privately to the repository owners. Include affected
version or commit, reproduction steps, impact and any suggested mitigation. Do
not include real credentials, customer telemetry or exploit a live cluster.

External integration credentials, including NVIDIA NIM and GitHub tokens,
remain secrets and must be rotated through their respective providers if
compromised.

When NIM is enabled, the configured provider receives redacted service and
alert labels, selected RCA scores and operator guidance. Plan notifications
send the plan ID and state to the configured webhook. Full investigation
evidence remains in the dashboard.
