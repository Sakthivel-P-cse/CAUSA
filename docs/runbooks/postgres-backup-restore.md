# Postgres backup, restore and drill

Causa keeps incident state, RCA reports, remediation plans and their audit events
in one Postgres database. Losing it loses the audit trail of every approved
cluster change, so backups and a tested restore are required before any
deployment outside a local cluster.

## What to back up

- Database `causa` (all schemas, including `groundtruth`).
- Roles are not in the dump; recreate them from the Secret used by the grants job.
- The Helm values or Secret that hold the role passwords.

## Backup

Run from a host that can reach the service, or from a `postgres` pod:

```sh
PGPASSWORD="$PG_ADMIN_PASSWORD" pg_dump \
  --host "$PGHOST" --port 5432 --username causa \
  --format=custom --no-owner --file "causa-$(date -u +%Y%m%dT%H%M%SZ).dump" causa
```

Store the dump encrypted and off-cluster. Keep at least 7 daily and 4 weekly
copies. Record the file's SHA-256 next to it.

```sh
sha256sum causa-*.dump > causa-dumps.sha256
```

## Restore

Restore only into an empty database, never over a live one:

```sh
createdb --host "$PGHOST" --username causa causa_restore
pg_restore --host "$PGHOST" --username causa --dbname causa_restore \
  --no-owner --exit-on-error causa-<timestamp>.dump
```

After restore, run the schema migration job against `causa_restore` (or
`scripts/render-schema.sh | psql`) so any newer DDL is applied, then start the
services pointed at it only after the checks below pass.

## Checks after restore

- `SELECT count(*) FROM remediation_plans;` matches the dump's expectation.
- No plan is in `claimed`, `executing` or `observing` with a past `lease_until`.
  Those are reclaimed by the worker; confirm the worker logs the expiry.
- `SELECT count(*) FROM remediation_events` is not lower than before the backup.
- `GET /api/health` on the dashboard reports `postgres: true`.

## Quarterly drill

1. Restore the latest dump into `causa_restore` on a scratch instance.
2. Run the checks above and the lease drill: `scripts/drill-remediation-leases.sh`
   against the restored database.
3. Record the date, dump name, restore duration and any failed check in the ops log.
4. Drop `causa_restore` when done.

A drill that has not been run in the last 90 days counts as a failed release gate
(see [production readiness](../production-readiness.md)).
