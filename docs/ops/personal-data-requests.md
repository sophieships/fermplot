# Personal data requests

Use this runbook to respond to one person's request about their data in the live
deployment. Follow the [privacy notice](https://fermplot.com/privacy).

## Verify and record the request

1. Record the receipt date, the address on the account or request, and what the person
   wants.
2. Keep the record in the private operations log.
3. Verify control of the address before you disclose or change data.
4. If the person no longer controls the address, verify their identity through an
   existing trusted channel.
5. Confirm the scope with the person before you delete or restrict an account.
6. Reply within 30 days of receipt, even if verification is still open.
7. In the reply, give the outcome, any limits, and when the person can expect any
   remaining steps.

For a correction, use the account editor for display names. For an address or access
request correction, confirm the replacement values and have the database owner change
the live record during maintenance. Audit snapshots record the values at the time of
each event. For a limit on use, record the agreed scope in the private operations log.
Deactivate the account if the person requests a pause in access. Deactivation revokes
sessions and delegated credentials.

## Find and export the rows

On a trusted machine with access to the deployment database, set up the libpq
connection for the database owner. Use the role from `MIGRATION_DATABASE_URL` in the
[deployment guide](deploy-production.md). From the repository root, start `psql`
with its history disabled and set a private file mode. Choose a private output
directory outside the checkout and replace `<private-directory>` below.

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

The JSON contains the account, access requests, sessions, platform roles and workspace
memberships. It also holds delegated credentials with their grants and last-use records.
It also holds the workspace names and slugs generated from the requester's name, and
the matching audit rows. It excludes password and credential hashes and refresh token
identifiers.

Review the file before sending it. Remove other people's details and workspace content the
requester cannot see. Deliver the file over a verified private channel, then remove
the working copy.

The [subject query](../../scripts/ops/personal-data-subject.sql) matches audit rows
by `principal_id` or by the `target_id` for a user, access request or delegated
credential. It also reads the email in both audit snapshots to find identity records
whose account or access request is missing. Review older rows that lack a principal
ID if the request covers those dates. Use corroborating records to identify a person
because display names can repeat. Review any separately reported copies in
workspace-authored text with the workspace owner.

| Audit target and action | Identity data in the snapshots |
| --- | --- |
| `user` · `create` | Account creation by an administrator or access approval records email and display name. |
| `user` · `update` | Account edits record email and display name in both snapshots. Invite acceptance and password reset record both in the resulting snapshot. |
| `user` · `update` with `invite_issued`, `membership_assigned`, `membership_revoked` or `platform_role_granted` | The target identifies the account. The snapshot records the event and its expiry or role details. |
| `access_request` · `review` | Approval and decline record the requester's email and display name. Approval also records the new account ID and workspace slug. |
| `user` or `access_request` · `update` with `notification: failed` | The target identifies the intended account or request. The snapshot records the delivery failure. |
| `delegated_credential` · `create` or `update` | Issue and revocation snapshots carry the credential label under `name`. |

## Delete or anonymize the rows

Use a maintenance window. Pause the backend and worker and stop other operator writes
until the transaction commits. Export first to capture the user ID, access request IDs
and audit IDs for verification. Open a fresh owner session as above and enter the same
verified address.

```sql
\prompt 'Verified email address: ' email
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT set_config('fermplot.privacy_email', :'email', true) AS privacy_email \gset
\i scripts/ops/personal-data-subject.sql
\i scripts/ops/delete-personal-data.sql
```

The script prints the matched user and access request IDs, their email addresses,
and counts by table before making changes. It raises an error if there is no user
or access request. Keep the transaction open while you compare the printed user ID
and email with the export. For a person without an account, compare the access
request IDs and addresses. Run `ROLLBACK;` if any identity differs or an error
occurs. Commit only after the identities match.

```sql
COMMIT;
\q
```

Run the export again to verify the result. Look up the captured audit IDs directly in
`audit_logs` and check that they show the actor and event without the fields the
script cleared. [Workspace ownership and authorization](../contracts/workspace-ownership.md#audit-trail)
defines the audit trail rules.

Approving an access request can name the new workspace after the requester. The
script replaces each label that still matches the generated name or slug with a
label based on the workspace ID. It keeps member-chosen labels and workspace data.
In the person's identity audit snapshots, it clears name and slug fields that hold
the generated workspace labels.

Command receipts pin delegated credentials used on recorded commands. For those
credentials, the script locks the table while it redacts the label and replaces the
hash under the owner's authority. It re-enables the credential update trigger before
commit. It keeps the account inactive under a placeholder address so those receipts
retain their links. It deletes the account outright when no receipt pins its credential.

After committing, search the mailbox configured by `ACCESS_REQUEST_NOTIFY_TO` for
all access-request notifications for the verified address. These messages contain
the person's name, email, organization and reason. They have no scheduled expiry.
Delete the matching messages from the mailbox and remove the matching copies from
its trash.

Tell the person which live rows you removed or anonymized, what happened to the
operator mailbox copy, and that the audit trail keeps actor names.
[Backups](data-volume-recovery.md) keep copies for 35 days and
[operational logs](logs.md) keep copies for 30 days. Explain that those copies expire
on that schedule. Keep the deletion record privately until the last copy expires
so a restore during that period can reapply the deletion before reopening the service.
