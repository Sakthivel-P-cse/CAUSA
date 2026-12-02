# Causa improvement plan

Status: proposed · Last updated: 2026-12-01 · Owner: Sakthivel P

This plan lists the remaining work to take Causa from "development and controlled
evaluation" to a system that can safely run proposal-only in a real cluster and,
later, auto-remediate behind the gates in [production readiness](production-readiness.md).
Every item names the problem, the evidence in the code, the smallest change that
fixes it, how to verify it, and its size (S ≤ half a day, M ≤ 2 days, L > 2 days).

Items are ordered by priority. Work top to bottom; do not start a P2 item while a
P0 item in the same area is open.

**Status markers.** An item heading ends with `[DONE]` once it is implemented with
its test, `[PARTIAL]` when part of it is done (a **Remaining** line says what is
left) or `[CLOSED: no change needed]` after verification; headings without a
marker are `TODO`. Move finished items' one-line summary into the "Already fixed"
paragraph of section 0 and delete their body, so this file only lists open work.

---

## 0. Baseline (where the code stands today)

Verified on 2026-12-01 after two bug-hunt passes:

| Check | Result |
| --- | --- |
| `incident-detection` suite (`PYTHONPATH=. pytest -q tests`) | 405 passed, 2 skipped |
| Root suite (`PYTHONPATH=incident-detection:. pytest -q tests`) | 51 passed |
| Frontend `npm run lint` and `npm test` | clean, 10 tests pass |
| `pyflakes` over non-test Python | clean |
| `helm lint` on dashboard, stage-2 and worker charts | clean |

Already fixed in those passes (do not redo): approval compare-and-set
(`StaleStateError`), reject state guard, configmap allowlist bypass, Kubernetes
name validation, SPA path traversal, NaN/Inf handling in Prometheus parsing, NIM
confidence, `clamp01` and the policy floor, fabricated synthetic confidence,
execution-time plan rebuild removed, rollback no-op revision, PR path containment,
trace-id validation, FastAPI `Query(enum=)` incompatibility, chaos harness
`NameError`, worker exception handling, explicit cluster identity
(`CAUSA_CLUSTER_NAME`), dashboard planner RBAC and `kubectl`, `.dockerignore`.

---

## 1. Guiding rules

1. **Fail closed.** Any uncertainty about identity, state, confidence or outcome
   must stop a mutation, never permit one.
2. **Proposal-only until the gates pass.** Nothing in this plan turns on
   `CAUSA_REMEDIATION_AUTO_APPLY`; that is a separate, evidence-backed decision.
3. **Smallest change that works.** Reuse Postgres, the existing stores and the
   existing charts before adding a service, queue or dependency.
4. **One check per fix.** Every P0/P1 fix lands with one test that fails without it.
5. **Docs match code.** When an item lands, update or delete the doc it touches.

---

## 2. P0 — Safety and correctness of remediation

These close gaps where the system can mutate a cluster in a way an operator did
not intend. Do all of them before any shared or production deployment.

### P0-1 Re-approval can re-run a mutation that already happened (S) [DONE]

- **Evidence:** `APPROVABLE = {"proposed", "failed", "rolled_back"}` in
  `dashboard/backend/remediation_store.py`. A `failed` plan whose `apply_result.attempted`
  is `True` (or `None`, meaning unknown) can be approved again and the worker will
  execute the same mutation a second time. `remediation/auto.py` claims "the
  idempotency key remains the barrier", but `idempotency_key` is only unique per
  row; re-approving the same row is not blocked by anything.
- **Change:** in the approve route, allow re-approval of `failed`/`rolled_back`
  only when `apply_result.attempted is False`. Otherwise return 409
  `already_attempted` with the message "re-propose to get a fresh plan against
  current state". Mirror the check in `auto.py` (it already requires
  `attempted is False`; keep them in one helper, e.g. `RemediationStore.can_reapprove(row)`).
- **Verify:** test that approving a failed row with `attempted: True` and with
  `attempted: None` returns 409; `attempted: False` succeeds.

### P0-2 `required_approvals` is never enforced (M) [DONE]

- **Evidence:** every branch sets `required_approvals` on the `TypedPlanSpec`, and
  `risk_tier_for` returns it, but no code reads it. One click approves any plan,
  including `code_fix_pr` (risk tier `high`).
- **Depends on:** P0-4 (real approver identity), otherwise "distinct approvers"
  is just distinct strings typed into a form.
- **Implementation steps:**
  1. **Quorum source.** Add `approvals_by_risk: {"low": 1, "medium": 1, "high": 1}`
     to `runtime/profile.py` (`ProfileConfig` + `_default_profile_dict`) and a
     `required_approvals_for(risk_tier)` helper. The effective quorum is
     `max(spec.required_approvals, required_approvals_for(spec.risk_tier))`, so a
     stored spec can raise but never lower the profile floor. Defaults of 1 keep
     today's behaviour.
  2. **Votes are bound to the spec.** A vote is a `remediation_events` row
     `event_type='approval_vote'`, `payload={"by": <identity>, "spec_hash": <sha256
     of canonical plan_spec JSON>}`. Reuse `plan_schema.fingerprint_payload` for the
     hash. A refreshed spec (`upsert_proposed`) changes the hash, so old votes stop
     counting.
  3. **Schema.** In `helm/postgres/templates/schema-migrate-job.yaml`:
     `CREATE UNIQUE INDEX IF NOT EXISTS uq_remediation_vote ON remediation_events
     (plan_id, (payload->>'by'), (payload->>'spec_hash')) WHERE event_type =
     'approval_vote';` — the database, not the route, rejects double votes.
  4. **Store.** New `RemediationStore.record_vote(plan_id, by, expected) ->
     dict` running one transaction: `SELECT ... FOR UPDATE` the plan row; require
     `status in APPROVABLE`, `not reapproval_blocked(row)` and the same
     `plan_spec` as `expected` (else `StaleStateError`); insert the vote (unique
     violation → `DuplicateVoteError`); count distinct voters for the current
     hash; when the count reaches the quorum, `UPDATE ... SET status='approved',
     decided_at=NOW(), decided_by=<comma-joined voters>`. Returns
     `{"votes": n, "required": m, "approved": bool}`. File store: refuse quorum > 1
     with 409 `quorum_requires_postgres` (fail closed, no second implementation).
  5. **Route.** `POST /api/remediation/plans/{id}/approve` calls `record_vote`
     instead of `set_status`; responds 200 with the vote summary; 409
     `already_voted` on `DuplicateVoteError`. `reject` stays a single-person veto.
  6. **Automation.** `remediation/auto.py` never casts votes when the quorum is
     above 1; it records `auto_approve_skipped` with reason `requires_human_quorum`.
  7. **Frontend.** `RemediationReview.jsx`: show "Approvals n/m" and the voters from
     `plan.events`; disable "Approve" when the signed-in identity (from
     `/api/whoami`, P0-4) already voted; the success message says "vote recorded"
     until the plan is `approved`.
- **Tests:** quorum 2 — first vote leaves `proposed` with `votes=1`; same voter
  again → 409 `already_voted`; second distinct voter → `approved`; a spec refresh
  between votes resets the count and the stale vote → 409 `stale_plan`; auto path
  with quorum 2 does not approve; file store with quorum 2 → 409.

### P0-3 Expired plans stay `proposed` forever (S) [DONE]

- **Evidence:** expiry is only checked at execution (`policy.check_plan_executable`
  then `worker.execute_plan` sets `expired`). The queue and the approve route keep
  offering stale plans; the operator approves, the worker immediately expires it.
- **Change:** (a) the approve route runs `spec.is_expired()` first and returns 409
  `expired` after setting the status to `expired`; (b) `claim_next`'s existing
  sweep statement also marks `proposed`/`approved` plans past `expires_at` as
  `expired`. No new process.
- **Verify:** a plan with `expires_at` in the past cannot be approved and shows as
  `expired` in the list after one worker poll.

### P0-4 Operator identity is self-declared (M) [PARTIAL]

**Remaining:** the proxy identity header, `/api/whoami` and unauthenticated marking are done; the `feedback_by` column and the Helm check against header spoofing are still open.

- **Evidence:** `DecisionBody.decided_by` and `acked_by` come from the request body;
  the dashboard has no authentication (by design, see `SECURITY.md`). The audit
  trail therefore records whatever the browser sends.
- **Approach (smallest viable):** trust an identity header set by the
  authenticating reverse proxy that `SECURITY.md` already requires
  (`X-Forwarded-User`, or `X-Auth-Request-Email` from oauth2-proxy).
- **Implementation steps:**
  1. **One dependency.** In `dashboard/backend/dependencies.py` add
     `operator_identity(request: Request) -> str`: read
     `CAUSA_TRUSTED_IDENTITY_HEADER`; when set, return the stripped header value
     (max 200 chars) or raise `api_error(401, "unauthenticated", ...)`; when unset,
     return `"unauthenticated:" + (claimed or "operator")` where `claimed` is the
     body value, so local-dev audits are distinguishable.
  2. **Routes.** Inject `actor: str = Depends(operator_identity)` into
     `remediation.approve`, `reject`, `propose`, `regenerate`, `ensure` and
     `incidents.post_ack`, `post_snooze`, `post_feedback`. Pass `actor` as
     `decided_by` / `acked_by`, and add `{"actor": actor}` to the `proposed` and
     `regenerated` event payloads. Body fields `decided_by` / `acked_by` are only
     used in the unauthenticated fallback.
  3. **Feedback attribution.** `ALTER TABLE rca_reports ADD COLUMN IF NOT EXISTS
     feedback_by TEXT` in the migrate job; `DashboardStore.update_feedback` writes it.
  4. **Whoami.** `GET /api/whoami` returns `{"identity": ..., "authenticated":
     bool}` so the UI can show who is signed in and P0-2 can disable a second vote.
  5. **Spoofing guard.** The header is only trustworthy if the dashboard is
     reachable solely through the proxy. In `causa-product-dashboard`'s
     `deployment.yaml`, `fail` when `production` is true, `env.CAUSA_TRUSTED_IDENTITY_HEADER`
     is set and `networkPolicy.enabled` is false; document that
     `allowedIngressNamespaces` must contain only the proxy's namespace.
  6. **Frontend.** Stop sending `acked_by: 'operator'` / `decided_by`; show
     "Signed in as …" in the shell from `/api/whoami`; on 401 show "Sign in through
     the Causa proxy" instead of a generic error.
- **Tests:** header configured — request without it → 401; with it, the stored
  `decided_by`/`acked_by` equals the header and ignores the body; header unset →
  `unauthenticated:<body value>`; `/api/whoami` reflects both modes;
  `helm template` with production + header + no NetworkPolicy fails.

### P0-5 Cross-site request forgery on mutating routes (S) [DONE]

- **Evidence:** routes such as `/api/incidents/{id}/ack` accept a body-less POST.
  A page on another origin can submit a plain HTML form to them from an
  operator's browser; CORS does not stop simple form POSTs. Plan approval is
  partially protected by unguessable UUIDs; acks, snoozes and `/ensure` are not.
- **Change:** a tiny FastAPI middleware rejects non-GET requests to `/api/*`
  unless `Content-Type` is `application/json` **or** a custom header
  (`X-Causa-Request: 1`) is present. Browsers cannot send either cross-origin
  without a CORS preflight. Update `apiFetch` to always send the header.
- **Verify:** a `text/plain` POST without the header returns 403; the frontend
  still works.

### P0-6 Concurrent `/ensure` creates duplicate proposals (S) [DONE]

- **Evidence:** opening an incident in two tabs runs `auto_remediate_from_report`
  twice; both see no `proposed` plan and both insert.
- **Change:** a partial unique index
  `CREATE UNIQUE INDEX ... ON remediation_plans (incident_id) WHERE status = 'proposed'`
  in the schema migration job; `create_proposed` catches the unique violation and
  returns the existing row. The `force_new` paths (regenerate / manual prompt)
  first mark the previous proposed plan `superseded` (new terminal status) so the
  index holds.
- **Verify:** two concurrent `create_proposed` calls for one incident yield one
  row; regenerate supersedes the previous one.
- **Implementation note:** the existing `idx_remediation_plans_idempotency` unique
  index covers every status, and `TypedPlanSpec._compute_idempotency_key` depends
  only on action, target, before-fingerprint, patch and incident. Regenerating a
  plan whose spec does not change (every `config_patch` regenerate, since NIM only
  rewrites the text) therefore hits a unique violation and returns 500 in
  Postgres mode. The index is being narrowed to active statuses
  (`proposed`, `approved`, `claimed`, `executing`, `observing`) as
  `uq_remediation_plans_active_idempotency`, and the status CHECK constraint is
  re-created to allow `superseded`. A violation of the narrowed index means "an
  identical plan is already in flight" and maps to 409, not 500.

### P0-7 Worker outcome on kubectl timeout is reported as plain failure (S) [DONE]

- **Evidence:** `_kubectl` turns a timeout into `(1, "", str(exc))`; adapters then
  report `status: failed` with `attempted: True`. A timed-out `kubectl patch`
  may still have applied. P0-1 then correctly blocks re-approval, but the UI
  message says "failed" rather than "outcome unknown".
- **Change:** return a distinct code (e.g. `124`) for `TimeoutExpired`, and have
  adapters set `attempted: None` with the error "kubectl timed out; outcome
  unknown, operator review required".
- **Verify:** a mocked `TimeoutExpired` produces `attempted: None`.

### P0-8 Config branch proposes disabling an unrelated feature flag (S) [DONE]

- **Evidence:** `remediation/branches/config.py:42-49` — when no flag key can be
  inferred from the candidate's flags, dev vector or explanation, it walks the
  live flagd ConfigMap and picks the **first** flag whose `defaultVariant` is not
  `off`, then proposes turning it off. That flag has no link to the incident; a
  legitimately enabled feature can be proposed for shutdown. Line 54 then picks
  `next(iter(variants))` as the target variant when no `off` variant exists,
  which may be the current value (no-op) or an arbitrary one.
- **Change:** fail closed — when the flag key is not derived from evidence, return
  the existing non-executable result ("could not identify the flag from RCA
  evidence"); when the flag has no `off` variant, do the same. Delete the
  fallback loop.
- **Verify:** a candidate without flag evidence against a ConfigMap with an enabled
  flag yields `executable: False` and no `plan_spec`.

---

## 3. P1 — Reliability and operability

### P1-1 Poison webhooks block the ingest queue (M) [DONE]

- **Evidence:** `IncidentStore.claim_webhook` holds a global advisory lock and
  retries the oldest row forever when `_process` raises. One permanently failing
  payload stops all ingestion.
- **Change:** add `attempts INTEGER NOT NULL DEFAULT 0` and `last_error TEXT` to
  `trigger_webhooks` (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, both the
  configmap and the migrate job). On failure, increment in a separate
  transaction; after `TRIGGER_MAX_ATTEMPTS` (default 10) move the row to
  `trigger_webhooks_dead` and continue. Expose `ingest_webhook_dead_total`.
- **Verify:** a payload that always raises is dead-lettered after N attempts and the
  next webhook is processed.

### P1-2 Abandoned outbox rows are invisible (S) [DONE]

- **Evidence:** `pending_outbox` silently ignores rows with `attempts >= 20`.
- **Change:** count them in `/metrics` (`ingest_outbox_abandoned`) with one
  `SELECT count(*)`; add a Prometheus alert rule in the existing rule pack.
- **Verify:** rule pack passes `scripts/check-prom-rules.sh`.

### P1-3 RCA trigger retries forever (S) [DONE]

- **Evidence:** `RCAStore.process_trigger` now backs off 30 s on failure but never
  gives up, so a permanently missing incident (`LookupError`) is retried
  indefinitely.
- **Change:** add `attempts` to `rca_trigger_queue`; after N attempts, write an
  abstain report with reason `processing_failed` so the incident is visible in
  the dashboard instead of silently pending.
- **Verify:** a trigger for a non-existent incident becomes an abstained report.

### P1-4 Process-global counters are not thread-safe (S) [DONE]

- **Evidence:** `ingest/trigger/app.py` and `rca/trigger/app.py` mutate module
  globals with `+=` from several worker threads.
- **Change:** a tiny `Counter` class with a `threading.Lock` in one shared module,
  used by both apps. Keep the hand-written exposition format; do not add
  `prometheus_client` for a few counters.
- **Verify:** 8 threads × 10 000 increments equals 80 000.

### P1-5 No connection pooling (M)

- **Evidence:** seven `psycopg.connect(` call sites; every store method opens a new
  TCP+TLS+auth connection. The dashboard SSE stream does this every 5 s per tab.
- **Change:** add `psycopg_pool.ConnectionPool` (already part of the psycopg
  project) behind each store's `_connect()`, sized by env (`CAUSA_PG_POOL_MAX`,
  default 5). The call sites do not change.
- **Verify:** load test of `/api/incidents` shows a stable number of server
  connections (`pg_stat_activity`).

### P1-6 Dashboard loads every incident on every request (M) [PARTIAL]

**Remaining:** single-incident lookups are filtered in SQL; list pagination and the shared SSE snapshot are still open.

- **Evidence:** `DashboardStore.list_incidents_joined` selects all reports and all
  orphan incidents, then filters and paginates in Python. `get_report`,
  `get_history_item` and the SSE stream call it too.
- **Change:** in Postgres mode, push `ORDER BY triggered_at DESC LIMIT/OFFSET`,
  `WHERE incident_id = %s` (for `get_report`) and the status filter into SQL. Keep
  the in-Python filters for the fuzzy `q` search. Make the SSE stream share one
  background snapshot (refreshed every 5 s) instead of one query per client.
- **Verify:** `EXPLAIN` uses `idx_*_triggered_at`; response time is flat from 100 to
  100 000 incidents in a seeded database.

### P1-7 Synchronous NIM calls hold request threads for up to 9 minutes (M) [DONE]

- **Evidence:** `CAUSA_NIM_TIMEOUT_S` defaults to 180 s and `/propose` makes up to
  three NIM calls in the request thread.
- **Change:** lower the default to 30 s and cap total NIM time per proposal at 60 s
  (shared deadline). If that is still too slow in practice, move proposals to a
  `remediation_jobs` table processed by the existing worker loop and have the UI
  poll; do not add a queue service.
- **Verify:** a NIM stub that sleeps 120 s makes `/propose` return in about 60 s
  with a rules-only plan.

### P1-8 Remediation worker has no health endpoint (S) [DONE]

- **Evidence:** the worker chart has no probes; a wedged worker looks healthy.
- **Change:** write a heartbeat timestamp file under `/tmp` each poll; add an
  `exec` liveness probe that fails when it is older than 3 × poll interval.
- **Verify:** `helm template` shows the probe; killing the loop (test hook)
  fails the probe.

### P1-9 Structured logs with incident correlation (S) [DONE]

- **Change:** one `logging.Formatter` that emits JSON with `incident_id` and
  `plan_id` when present in `extra`; enable with `LOG_FORMAT=json`. Update the
  handful of log calls on the incident and plan paths to pass `extra`.
- **Verify:** one incident can be traced across ingest → RCA → dashboard → worker
  with a single `incident_id` query in Loki.

### P1-10 Backup, restore and lease drills (S, process) [DONE]

- **Evidence:** required by `production-readiness.md`; the lease drill script
  exists (`scripts/drill-remediation-leases.sh`) but there is no backup/restore
  runbook.
- **Change:** add `docs/runbooks/postgres-backup-restore.md` with `pg_dump`
  / restore commands and a quarterly drill checklist.

---

## 4. P1 — Build, dependencies and CI

### P1-11 Unpinned dependencies broke the dashboard silently (M) [DONE]

- **Evidence:** `dashboard/backend/requirements.txt` has `fastapi>=0.115.0`; FastAPI
  0.165 removed `Query(enum=)` and the backend stopped importing. CI did not catch
  it because the root tests that import `dashboard.backend.main` are not run in CI.
- **Change:** generate lock files with `uv pip compile` for
  `dashboard/backend/requirements.txt` and `incident-detection` (dev + trigger
  extras) and install from them in Dockerfiles and CI. Add Dependabot for pip,
  npm and GitHub Actions, grouped weekly.
- **Verify:** `pip install -r requirements.lock` then the test suites pass.

### P1-12 Root tests are not in CI (S) [DONE]

- **Evidence:** `.github/workflows/eval.yml` only runs `pytest tests` inside
  `incident-detection`. The root `tests/` (dashboard, ack store, scorer, legacy
  kernel, new `test_remediation_cas.py`) never run in CI.
- **Change:** add a step `PYTHONPATH=incident-detection:. pytest -q tests` from the
  repository root (now passing locally), plus a smoke step that imports
  `dashboard.backend.main` and calls `/health` with `TestClient`.
- **Verify:** CI fails when `dashboard.backend.main` cannot import.

### P1-13 Static analysis in CI (S) [DONE]

- **Change:** add `ruff` with rule sets `F` (pyflakes), `E9`, `B` (bugbear) and
  `S` (bandit subset) to CI. The code is pyflakes-clean today, so start strict for
  `F`/`E9` and use a baseline for `B`/`S`. Add `shellcheck` for `*.sh`.
- **Verify:** CI fails on an undefined name (the class of bug behind the chaos
  harness `NameError`).

### P1-14 Multi-arch images (S) [DONE]

- **Evidence:** all three Dockerfiles download `linux/amd64` kubectl.
- **Change:** use BuildKit's `ARG TARGETARCH` in the URL; build with
  `docker buildx --platform linux/amd64,linux/arm64` in CD.
- **Verify:** `docker buildx build --platform linux/arm64` succeeds.

### P1-15 Node version drift (S) [DONE]

- **Evidence:** CI uses Node 22, the dashboard image builds with `node:20-alpine`.
- **Change:** use `node:22-alpine` in `dashboard/Dockerfile` and add
  `"engines": {"node": ">=22"}` to `package.json`.

### P1-16 Image vulnerability scanning (S) [DONE]

- **Change:** run `trivy image --exit-code 1 --severity CRITICAL` on each built
  image in CD.

---

## 4a. P1 — Security hardening

### P1-17 Database roles created with password = role name (S) [DONE]

- **Evidence:** `helm/postgres/templates/schema-migrate-job.yaml:266,269`,
  `rca-engine-grants-job.yaml:80,83` and `configmap.yaml:232,237` create
  `rca_engine` and `causa_eval` with `PASSWORD 'rca_engine'` / `'causa_eval'`, and
  nothing rotates them. `causa_remediator` is handled correctly (secret +
  `ALTER ROLE ... PASSWORD` every run). In production the stage-2 Secret must
  either contain the default password or someone alters it by hand; any pod that
  can reach Postgres can log in as `rca_engine`.
- **Change:** mirror `causa_remediator`: add `rca-engine-password` and
  `eval-password` keys to `templates/secret.yaml` (values `auth.rcaEnginePassword`,
  `auth.evalPassword`), pass them to the grants job as env, and run
  `ALTER ROLE rca_engine PASSWORD :'rca_engine_password'` (same for `causa_eval`)
  on every run. Drop the literal passwords from all three templates.
- **Verify:** `helm template` output contains no literal role passwords; logging in
  as `rca_engine` with the old default fails after the job runs.

### P1-18 Source-file read through an unvalidated candidate name (S) [DONE]

- **Evidence:** `remediation/branches/applogic.py:65-72` builds
  `root / f"src/{node}/"` from `candidate.node_id` for any service not in
  `SERVICE_SOURCE_MAP`, and `propose_code_fix_pr` (line 162) reads up to 6000
  characters of the resolved file into the plan (`source_excerpt`, shown in the
  dashboard). Node IDs come from telemetry `service.name`, which any instrumented
  workload chooses; a value containing `../` reads files outside the repository.
- **Change:** return the non-executable result when `not is_k8s_name(node)`
  (`plan_schema.is_k8s_name` already exists), and resolve the path and require it
  to stay under the search root (same containment helper as `apply/github_pr._inside`).
- **Verify:** `node_id="../../etc/passwd"` produces no excerpt and no plan spec.

### P1-19 PR writer trusts the plan's `repo`; developer path baked in (S) [DONE]

- **Evidence:** `remediation/apply/github_pr.py:40` uses
  `patch.get("repo") or CAUSA_REMEDIATION_REPO`, so the repository the worker
  writes and pushes from comes from the stored plan, not the deployment.
  `applogic.py:198` fills it with `_search_roots()[0]`, a filesystem path from the
  proposing pod, and `applogic.py:59` hard-codes
  `/home/bhuvi/PROJECTS/opentelemetry-demo`. The canned `_patch_ops` demo fixes
  (`applogic.py`, `payment`/`cart`/`checkout`/...) apply under every profile.
- **Change:** the worker uses only `CAUSA_REMEDIATION_REPO` (fail if unset); drop
  `repo` from the patch; delete the hard-coded developer path; return no
  `file_ops` unless the active profile is `otel-demo`.
- **Verify:** a plan with `patch.repo="/"` opens no PR and writes nothing.

### P1-20 Two dashboard Helm charts have drifted (S) [DONE]

- **Evidence:** `incident-detection/helm/causa-dashboard` (installed by
  `incident-detection/scripts/bootstrap.sh:62`) and
  `dashboard/helm/causa-product-dashboard` (referenced by the README) deploy the
  same `causa/dashboard` image. The ServiceAccount, planner Role, `kubectl` cache
  volume and `CAUSA_CLUSTER_NAME` were added only to the second, so a bootstrap
  install cannot produce executable plans from the dashboard.
- **Change:** keep `dashboard/helm/causa-product-dashboard`, point
  `bootstrap.sh` at it, delete the other chart.
- **Verify:** `git grep helm/causa-dashboard` returns nothing; `helm lint` passes.

### P1-21 NetworkPolicy and pod hardening gaps (M) [PARTIAL]

**Remaining:** Postgres ingress and worker egress policies exist; non-root security contexts for the remaining workloads are still open.

- **Evidence:** only `causa-ingest`, `stage2-rca` and `causa-product-dashboard`
  ship a NetworkPolicy. Postgres (incident data, plans, ground truth) and the
  remediation worker have none; the Postgres, MinIO, Loki, Tempo, Mimir,
  Prometheus and OTel workloads set neither `runAsNonRoot` nor
  `readOnlyRootFilesystem`.
- **Change:** a Postgres ingress policy allowing only the Causa namespaces; a
  worker policy with no ingress; `runAsNonRoot` and a non-root UID where the
  upstream images support it (Postgres, MinIO, Prometheus and Loki do).
- **Verify:** from a pod in `default`, `pg_isready` against Postgres times out.

### P1-22 Runbook link accepts any URL scheme (S) [DONE]

- **Evidence:** `dashboard/frontend/src/pages/IncidentInvestigation.jsx:393-394`
  renders the alert's `runbook_url` annotation directly as `href`. React 18 only
  warns on `javascript:` URLs, it does not block them.
- **Change:** render the link only when `new URL(value).protocol` is `http:` or
  `https:`; otherwise show the text.
- **Verify:** a report with `runbook_url="javascript:alert(1)"` renders no anchor.

---

## 5. P2 — Code health and simplification

### P2-1 Retire the legacy root kernel (L)

- **Evidence:** root `contracts/`, `graphs/`, `isolation/`, `scoring/`, `fixtures/`
  are an older diverged copy of the `incident-detection` packages. They are used
  only by eight root tests, `rca/anomaly/auto_baseline.py` (used by
  `scripts/capture_live_baselines.py`) and `shared/discovery/`. Two `contracts`
  packages on one `sys.path` already caused two permanently failing tests.
- **Change, in steps:**
  1. For each of the eight root kernel tests, check whether `incident-detection/tests`
     covers the same behaviour. Port what is missing to the new kernel.
  2. Point `rca/anomaly/auto_baseline.py` and `shared/discovery/` at
     `incident-detection` imports, or move them under `incident-detection/` if
     they are still used.
  3. Delete the root packages and the ported tests in one commit.
- **Verify:** both suites pass; `git grep "^from contracts.types"` returns nothing.

### P2-2 Two `scripts` namespace packages (S) [CLOSED: no change needed]

**Note:** verified: only one importable script module exists and no names collide; no change needed.

- **Evidence:** root `scripts/` and `incident-detection/scripts/` both lack
  `__init__.py` and merge into one namespace package; imports such as
  `scripts.import_incident_acks` resolve by `sys.path` order.
- **Change:** turn importable scripts into modules of a real package
  (`dashboard/backend/tools/` for the ack importer) and keep `scripts/` for
  executables only.

### P2-3 `RemediationStore` dual implementation (M)

- **Evidence:** every method has a Postgres branch and a JSON-file branch with
  slightly different semantics (for example lease handling and event storage).
  The file store is "development only" but is used by tests and local demos.
- **Change:** replace the JSON file store with SQLite via the same SQL (both
  support `ON CONFLICT`, `RETURNING`, and partial indexes), so there is one
  implementation and one set of semantics. If that is too large, at least run
  the CAS and lease tests against both branches.
- **Verify:** the store test suite runs once per backend and passes on both.

### P2-4 Duplicate docs (S) [DONE]

- **Evidence:** `docs/rca_kernel.md` and `docs/scorer_c4.md` exist in both
  `docs/` and `incident-detection/docs/`.
- **Change:** keep one copy (in `docs/`), replace the other with a link.

### P2-5 Shared helpers repeated per module (S)

- **Evidence:** `_utcnow`, `_iso`, `_parse_iso`, `_truthy` and `_libpq_kv` are
  defined in several modules with small differences (for example timezone
  handling in `_parse_iso`).
- **Change:** one `runtime/util.py` (or `contracts/time.py`) with tested versions;
  replace copies. Do this only alongside other edits to those files.

### P2-6 `upsert_proposed` and `create_proposed` event payload duplication (S) [DONE]

- **Evidence:** the "proposed" event payload is built twice in `create_proposed`.
- **Change:** build it once before the branch.

### P2-7 Frontend type safety (L, optional)

- **Evidence:** the dashboard frontend is JavaScript; API shapes are implicit.
- **Change:** enable `// @ts-check` with JSDoc types on `src/api/*` first (no build
  change), then decide whether a TypeScript migration is worth it.

---

### P2-16 Unused graph builders (S) [DONE]

- **Evidence:** `incident-detection/graphs/construction.py` exports
  `build_infrastructure_graph`, `build_service_dependency_graph` and
  `build_trace_execution_graph`; no production module calls them (only
  `graphs/__init__.py` and tests). Their `_lookup` is O(nodes) per edge.
- **Change:** delete them and their tests together with P2-1, or move the one
  still-useful piece (`derive_call_type`) next to its caller.

### P2-17 Investigation actions fail silently (S) [DONE]

- **Evidence:** `IncidentInvestigation.jsx:282` (`onAck`) and `:359,369`
  (feedback buttons) have no `catch`. Feedback always fails without Postgres
  (`DashboardStore.update_feedback` raises "Feedback requires PostgreSQL" → 503),
  so the buttons silently do nothing in file mode; any ack error is an unhandled
  promise rejection.
- **Change:** one `runAction` helper in the page that sets an error message shown
  with `ErrorMsg` and always reloads (same pattern as the inbox bulk actions).

### P2-18 Service map ignores the absolute time window (S) [DONE]

- **Evidence:** `Graphs.jsx:52-53` deletes `start`/`end` from the scope, and
  `routers/graphs.py:25-27` only accepts `minutes`, so with an absolute range the
  map shows the last 5 minutes while the header says "absolute window".
- **Change:** accept `start`/`end` on `/api/graphs/service-dependency` (validated
  with `check_time_range`) and call `get_service_edges(window=<end-start>, at=end)`;
  stop deleting them in `Graphs.jsx`.

### P2-19 Remediation stats stop counting at 500 plans (S) [DONE]

- **Evidence:** `RemediationStore.stats` (`remediation_store.py:733-734`) counts
  `list_plans(limit=500)`, so "Total plans", "Awaiting review" and the success
  rate on the Overview and Statistics pages are wrong beyond 500 plans.
- **Change:** Postgres branch runs `SELECT status, fault_class, count(*) ... GROUP
  BY 1, 2`; keep the Python count for the file store.

---

## 6. P2 — RCA quality (evidence-driven)

These need the chaos corpus; they cannot be validated offline. Track progress
with the holdout report from `eval.corpus_pipeline`.

### P2-8 Build the labeled corpus (L, process)

- Run every chaos scenario at least 30 times across load levels and topologies,
  with `--verify-effect` and operator-confirmed ground truth, as described in
  `production-readiness.md`. The chaos harness `NameError` that prevented ground
  truth from being saved is fixed; re-run any scenarios that previously "ran" but
  stored nothing.

### P2-9 Gate releases on holdout quality, not only calibration shape (S) [DONE]

- **Evidence:** `eval/corpus_pipeline.build_release` sets `release_ready` when the
  calibration mapping is non-constant; holdout top-1, mean reciprocal rank and
  expected calibration error are reported but do not gate the release.
- **Change:** add minimums (`CAUSA_RELEASE_MIN_TOP1`, `CAUSA_RELEASE_MAX_ECE`) to
  `release_blockers`; check them in `calibration_gate.automation_calibrated` too.
- **Also:** `eval/calibration._isotonic_fit` (line 74-77) returns the identity map
  `[(0, 0), (1, 1)]` for an empty input, which `build_release` treats as a usable
  non-constant mapping (`corpus_pipeline.py:209`). If every calibration row is
  dropped by `_ranked`, the artifact says `release_ready: true` with `n=0`; only
  the runtime gate's `n >= 30` check stops it. Return `[]` for empty input and add
  `len(calibration_cases) >= min_calibration_per_stratum` to the release check.

### P2-10 Extend `failure_type` coverage (L)

- **Evidence:** only `Infra`, `Dependency` and `Resource` are assigned structurally;
  `AppLogic`, `Config` and `Data` stay NULL unless NIM classifies them.
- **Change:** add evidence features the kernel can gather cheaply: recent
  ConfigMap/flag changes in the window (`Config`), error-log signatures with stack
  traces in the alerted service (`AppLogic`), and database/cache error spans
  (`Data`). Evaluate each against the corpus before enabling.

### P2-11 Retry amplification metric gap (M)

- **Evidence:** `retry_rate` always returns `[]` (documented V1 gap).
- **Change:** derive it from span attributes (`http.resend_count`,
  `rpc.retry`) through the span-metrics connector, or from the OpenTelemetry Demo
  services that already emit retries; add it only when a real series exists.

### P2-12 Abstention quality (M)

- **Change:** report abstention precision/recall per stratum and tune
  `theta_low`/`theta_fire` only through `eval.tuning` against the training split.

---

### P2-13 Ground truth never joins RCA reports (M, blocks P2-8)

- **Evidence:** the chaos harness names incidents
  `<scenario>-<root>-<stamp>-<uuid8>` (`testbed/harness/run_scenario.py:116-121`),
  while every RCA report is keyed by the alert-derived
  `inc-<fingerprint>-<startsAt>` (`ingest/trigger/webhook.py:64-76`).
  `eval/live_store.py` joins `rca_reports` to `groundtruth.ground_truth` on
  equal `incident_id`, so the join is empty unless `--incident-id` was passed — and
  the alert's ID cannot be known before the alert fires. No other linking step
  exists, so the corpus pipeline has no rows to work with.
- **Change:** after the hold, the harness looks up `incidents` whose
  `triggered_at` lies in `[inject_start, inject_end]` and writes
  `(ground_truth_id, incident_id)` rows to a new `groundtruth.incident_links`
  table (operator confirms ambiguous multi-alert runs). `live_store` joins
  through that table.
- **Verify:** a harness run against a stub store with two opened incidents writes
  two links; the join returns both reports with the run's ground truth.

### P2-14 Corpus split can separate incidents from the same chaos run (S) [DONE]

- **Evidence:** `eval/corpus_pipeline.split_rows` (line 70) hashes each incident
  independently within its stratum. Multi-fault scenarios produce several
  incidents sharing one `inject_start` and telemetry window
  (`run_scenario._build_incidents`), and repeated alerts from one run share the
  same evidence; they can land in train and holdout at once.
- **Change:** hash a run key (`topology_id` + `inject_start` truncated to the
  minute, or the P2-13 ground-truth ID) instead of `incident_id`, so a run stays
  in one split.

### P2-15 Fault classifier keyword scoring is noisy (S) [DONE]

- **Evidence:** `classify/classifier.py:15-31` — patterns lack word boundaries
  (`bug` matches "debug", `host` matches "localhost"/"hostname", `memory`/`cpu`
  match routine messages), and every matching log line adds 1.0 without a cap, so
  50 repetitive lines outweigh the structural evidence (node kind ≤ 1.5, dev
  vector ≤ 1.0). The alert name is also prepended to the log list and scored a
  second time by the alert heuristics.
- **Change:** add `\b` boundaries, cap each class's log contribution (for example
  `min(count, 3) / 3`), and stop prepending the alert name to `logs`. Accept only
  if the corpus confusion matrix (`classify/failure_type_eval.py`) does not get
  worse.

---

## 7. P3 — Product and operator experience

### P3-1 Roles in the dashboard (M) [DONE]

With P0-4 in place, map identities to `viewer` and `approver` via an env
allowlist (`CAUSA_APPROVERS=alice@x,bob@x`). Hide approve/reject for viewers and
enforce it in the routes.

### P3-2 Notifications (M) [DONE]

Post to a Slack/Teams webhook when a plan is proposed, approved, fails, or
rolls back. Use the existing `remediation_events` insert as the hook; one
outbound HTTP call with a short timeout, failures logged, never blocking the
state change.

### P3-3 Audit export (S) [DONE]

`GET /api/remediation/plans/{id}/audit.json` returning the plan, spec, events and
approver identities; link it from the review page.

### P3-4 Incident grouping (M)

Group alerts that share a root-cause candidate within a time window so the
inbox shows one incident per cause instead of one per alert.

### P3-5 Accessibility pass (S) [PARTIAL]

**Remaining:** status regions and the bulk toolbar label are done; focus order in the review dialog is still open.

Keyboard focus order on the review modal, `aria-live` for status messages, and
contrast checks on status chips.

### P3-6 Runbook links on plans (S) [DONE]

Show the alert's `runbook_url` (already stored in `telemetry_refs`) on the
remediation review page next to the proposed action.

---

## 8. Sequencing and milestones

| Milestone | Status | Contents | Exit criteria |
| --- | --- | --- | --- |
| M1 — Safe proposals | DONE | P0-1, P0-3, P0-5, P0-6, P0-7, P0-8, P1-12, P1-13 | All P0 tests green in CI; root tests run in CI |
| M2 — Accountable approvals | PARTIAL | P0-4, P0-2, P3-3, P1-17, P1-18, P1-19, P1-22 | Approvals require a proxy identity; two-person rule works when configured; no default role passwords |
| M3 — Reliable pipeline | PARTIAL | P1-1 to P1-5, P1-8, P1-11, P1-20, P1-21 | Dead-letter and abandonment metrics exposed; pooled connections; lock files; one dashboard chart |
| M4 — Scale and ops | PARTIAL | P1-6, P1-7, P1-9, P1-10, P1-14 to P1-16 | 100k-incident load test flat; drills documented and run once |
| M5 — Clean codebase | PARTIAL | P2-1 to P2-6, P2-16 to P2-19 | One kernel, one store implementation, no duplicate docs |
| M6 — Evidence for automation | PARTIAL | P2-13, P2-14, P2-8 to P2-12, P2-15 | Ground truth joins reports; holdout report meets the release minimums per stratum |
| M7 — Operator experience | PARTIAL | P3-1, P3-2, P3-4 to P3-6 | Roles enforced; notifications delivered |

M1 and M2 are required before any deployment outside a local kind cluster. M6
is required before anyone considers `CAUSA_REMEDIATION_AUTO_APPLY=1`.

---

## 9. Risks and open questions

- **Proxy identity availability (P0-4).** If no authenticating proxy will be
  deployed, decide whether Causa should own login (NextAuth-style OAuth in the
  backend) instead. That is significantly larger; choose before M2.
- **Superseded status (P0-6).** Adding a terminal status touches the frontend
  filters and stats; list every `status in (...)` literal before the change
  (`git grep -n "rolled_back"` finds them).
- **Corpus cost (P2-8).** 30+ verified runs per stratum is days of cluster time.
  Start with the strata that map to auto-allowlisted actions only.
- **SQLite store (P2-3).** Partial unique indexes and `FOR UPDATE SKIP LOCKED`
  differ; leases may need a SQLite-specific `BEGIN IMMEDIATE` path. Prototype
  before committing.
- **Cluster identity (done).** `CAUSA_CLUSTER_NAME` defaults to
  `kind-gcp-demo-test` in all three charts; every non-local environment must
  override it, or plans from one cluster could be accepted by a worker in
  another cluster that kept the default.

---

KISS: every item reuses Postgres, the existing charts and the existing worker
loop; nothing adds a new service, and the order fixes mutation safety first.
