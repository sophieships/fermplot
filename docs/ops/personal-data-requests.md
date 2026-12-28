# Personal data requests

Runbook for responding to access, correction, restriction, or deletion requests under the
[privacy notice](https://fermplot.com/privacy).

## Verify and record

1. Log receipt date, address, and requested scope in the private operations log.
2. Verify control of the email address (or verify identity through an existing trusted
   channel) before disclosing or modifying data, and confirm deletion/restriction scope.
3. Reply within 30 days of receipt with the outcome, limits, and remaining retention
   windows. For pauses in access, deactivate the account (revoking sessions and delegated
   credentials).

## Export personal data

On a trusted host using the DB owner role (`MIGRATION_DATABASE_URL`) from the repo root,
export to a private (mode `0700`) directory outside the checkout:

```sh
umask 077
psql -X -qAt --set=ON_ERROR_STOP=1 --set=HISTFILE=/dev/null
```

```sql
\prompt 'Verified email address: ' email
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT set_config('fermplot.privacy_email', :'email', true) AS privacy_email \gset
\i scripts/ops/personal-data-subject.sql
\o '<private-directory>/personal-data.json'
\i scripts/ops/export-personal-data.sql
\o
COMMIT;
\q
```

Review the exported JSON before delivery (strip other people's data or workspace content
the requester cannot see), deliver over a verified private channel, and delete the
working copy.

## Delete or anonymize

During a maintenance window (backend, worker, and other operator writes paused), export
first to capture user, access-request, and audit IDs, then run inside an owner session:

```sql
\prompt 'Verified email address: ' email
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT set_config('fermplot.privacy_email', :'email', true) AS privacy_email \gset
\i scripts/ops/personal-data-subject.sql
\i scripts/ops/delete-personal-data.sql
```

Inspect the printed IDs, email addresses, and per-table counts before committing. Run
`ROLLBACK;` on any mismatch; otherwise run `COMMIT;`. The script replaces
requester-generated workspace names/slugs with ID-based labels while preserving
member-chosen names and workspace data, redacts receipt-pinned delegated credentials
(keeping the account inactive under a placeholder address), or deletes unpinned accounts
outright.

After committing:

1. Re-run the export and check the captured `audit_logs` rows (see
   [Architecture — audit trail](../architecture.md#audit-trail)).
2. Delete matching access-request notification emails (and trash copies) from the
   `ACCESS_REQUEST_NOTIFY_TO` mailbox.
3. Tell the requester what was removed/anonymized and note retention expiry:
   [S3 SQL backups](deploy-production.md#backups-and-restore) expire after 35 days and
   [CloudWatch logs](deploy-production.md#logs) expire after 30 days. Keep a private
   deletion record until those copies expire so any intervening restore reapplies the
   deletion before reopening.
