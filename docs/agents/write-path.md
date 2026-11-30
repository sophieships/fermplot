# The write path

Every workspace write is one chain from the browser to a receipt row. Read this before
answering "which function performs this write" or "what stops a retry from applying
twice"; the answer is spread over the files below and no single one of them states it.

## The chain, run rename as the example

```text
<RunActionsMenu>                      features/runs/components/run-actions-menu.tsx
  useRunCommand(runId).update(body)   features/runs/hooks/use-run-command.ts
    useReceiptCommand.run             hooks/use-receipt-command.ts   one command at a time
      useCommandReplay.begin          hooks/use-command-replay.ts    mints or reuses the key
      runsAPI.update(id, body, key)   lib/api/endpoints/runs.ts      Idempotency-Key header
        apiClient                     lib/api/client.ts              retries only keyed writes
PATCH /api/runs/{id}                  api/endpoints/runs.py          update_run -> run_command
  run_scoped_command                  api/command_routes.py
    _execute_command                  services/command_receipts.py
      pg_advisory_xact_lock           (workspace, principal, operation, key)
      assert_live_workspace_authority core/authorization.py
      check_visibility                visible_run, services/run_commands.py
      _committed_receipt              replay: answer the stored receipt, Command-Replayed: true
      handler                         update_run, services/run_commands.py   stages rows + audit
      CommandReceipt                  models/command_receipts.py   uq_command_receipts_scope_key
      commit                          the runner is the only committer
```

A route reaches the runner through `run_command` in `api/command_routes.py`, which
parses the path id, names the visibility check and shapes the receipt; the sample and
assay-result writers (`services/sample_commands.py`) take the same wrapper.

The runners are the only committers. `make lint-session-commits`
(`scripts/check_session_commits.py`) fails a commit anywhere else in `backend/app`
unless `backend/session-commit-allowlist.txt` lists it, once per call; the list only
shrinks.

## What each layer guarantees

- **Key.** `useCommandReplay` keeps one key per command signature. A response that is
  lost or `5xx` retains the key, so the next attempt of the same command replays; a
  refusal the user can act on clears it. `useDurableCommand`
  (`hooks/use-durable-command.ts`) keeps the key and request in the tab's session
  storage, and the screen sends an unsettled command again when it mounts. A route that
  creates an object, or whose repeat could store what the first attempt did not, takes
  `require_idempotency_key`; any other takes `optional_idempotency_key`, and the runner
  mints the key the request lacks (`docs/contracts/conventions.md`, "Idempotency keys").
- **Lock.** The advisory lock serialises attempts with the same key, so two in-flight
  retries cannot both run the handler.
- **Replay.** A committed receipt for the key answers the stored result with
  `Command-Replayed: true`. The same key with a different body is
  `409 idempotency_key_mismatch`.
- **Authority.** Membership and role are re-read inside the lock; a revocation during
  the request refuses it. A capability gate applies unless the operation is in
  `UNGATED_OPERATIONS`.
- **Receipt.** `command_receipts` is unique on (workspace, principal, operation, key)
  and its status code is `2xx` by CHECK; the receipt and the handler's rows commit
  together or not at all.
- **A deleted receipt re-arms its key.** Deleting a study deletes its commands'
  receipts and a workspace reset deletes the rest; the same key then runs the handler
  again. That is by design: the receipt's target is gone, so there is nothing to replay.

ADR-0001 (revision and receipt) and ADR-0002 (one runner) record why; `GLOSSARY.md`
defines command, receipt and data revision.

## Platform and credential writes

Platform writes (metrics, units, roles, settings) use `run_platform_command` in
`api/command_routes.py`. Platform data has no workspace to lock or to own a receipt.
The runner checks live platform admin authority, runs the handler, and commits the
change and audit row the handler stages.

Credential writes, such as sign-in and password reset, use a third runner with the
same bounded transaction and no authority check, receipt or idempotency key.

Decision: ADR-0003.
