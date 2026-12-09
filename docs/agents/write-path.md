# The write path

This guide follows a workspace command from the browser to its receipt row. It names
the function that performs the write and shows how the runner handles a retry.

## The chain, run rename as the example

```text
<RunActionsMenu>                      features/runs/components/run-actions-menu.tsx
  useRunCommand(runId).update(body)   features/runs/hooks/use-run-command.ts
    useReceiptCommand.run             hooks/use-receipt-command.ts   one command at a time
      useCommandReplay.begin          hooks/use-command-replay.ts    mints or reuses the key
      runsAPI.update(id, body, key)   lib/api/endpoints/runs.ts      Idempotency-Key header
        apiClient                     lib/api/client.ts              retries only keyed writes
PATCH /api/runs/{id}                  api/endpoints/runs.py          update_run -> run_command
  require_workspace_scientist        core/authorization.py         request admission
  run_scoped_command                  api/command_routes.py
    _execute_command                  services/command_receipts.py
      pg_advisory_xact_lock           (workspace, principal, operation, key)
      check_visibility                visible_run, services/run_commands.py
      _committed_receipt              replay: answer the stored receipt, Command-Replayed: true
      handler                         update_run, services/run_commands.py   stages rows + audit
      CommandReceipt                  models/command_receipts.py   uq_command_receipts_scope_key
      commit                          the runner is the only committer
```

A route reaches the runner through `run_command` in `api/command_routes.py`. The wrapper
parses the path ID, names the visibility check and shapes the receipt. The sample and
assay-result writers (`services/sample_commands.py`) use the same wrapper.

`make lint-session-commits` checks commits in `backend/app` that
`scripts/check_session_commits.py` detects. Outside the runners, those commits must
match the per-function counts in `backend/session-commit-allowlist.txt`. The list
only shrinks.

## What each layer guarantees

- **Key.** `useCommandReplay` keeps one key per command signature. The hook reuses the
  key after a lost response or a `5xx` so the next attempt can replay. It clears the key
  after a refusal the user can act on. `useDurableCommand`
  (`hooks/use-durable-command.ts`) keeps the key and request in the tab's session
  storage, and the screen sends an unsettled command again when it mounts. A route uses
  `require_idempotency_key` if a retry could store what the first request did not.
  Other routes use `optional_idempotency_key`. The runner creates a key if the request
  lacks one (`docs/contracts/conventions.md`, "Idempotency keys").
- **Lock.** The advisory lock serializes attempts with the same scoped key. After a
  committed attempt, the next matching attempt replays. After rollback it can run the handler.
- **Replay.** A committed receipt for the key answers the stored result with
  `Command-Replayed: true` after admission, visibility and any capability check. The same key with a
  different canonical path, precondition or validated body is `409 idempotency_key_mismatch`.
- **Authority.** Admission resolves the caller's credential, workspace and effective
  role. The runner uses that role, including any delegated ceiling. Changes to the
  caller's access take effect at the next admission. A capability gate applies unless
  the operation is in `UNGATED_OPERATIONS`. Workers check current authority with
  plain reads before preparing or publishing work admitted by an earlier request.
  Ingestion checks the current role of the actor named by each receipted job.
  Remaps and their reversals require scientist authority. Other jobs require technician.
- **Receipt.** The database allows one receipt per workspace, principal, operation and
  key. It requires a `2xx` receipt status. The runner commits the receipt and the handler's
  rows in one transaction. The receipt names the result's kind, ID and revision, if one
  applies. A run command's receipt carries the run's `data_revision` after the command.
- **A deleted receipt re-arms its key.** Deleting an experiment deletes its commands'
  receipts. A workspace reset deletes the rest. The same key then runs the handler
  again because the original target is gone.

ADR-0001 (revision and receipt) and ADR-0002 (one runner) record why. `GLOSSARY.md`
defines command, receipt and data revision.

## System response refresh

`execute_system_command` builds the internal principal for the owning workspace
and calls `_execute_command`. The runner checks the operation allowlist and reads
the current workspace and system identity. The handler locks
the experiment and selects stale pairs without an `If-Match` precondition. The key
hashes the experiment, cause and selected pairs. A refused command records its
audit row through `execute_bounded_command` after rollback.

## Platform and credential writes

Platform writes (metrics, units, roles, settings) use `run_platform_command` in
`api/command_routes.py`. Platform data has no workspace to lock or to own a receipt.
The request's admission check supplies platform-admin authority. The runner commits the
change and any audit entries the handler stages. See the inventory's
[no-op rule](../contracts/workspace-writer-inventory.md#audit-trail).

Credential writes, such as sign-in and password reset, use a third runner with the
same bounded transaction and no authority check, receipt or idempotency key.

Decision: ADR-0003.
