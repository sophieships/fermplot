# Mutation scores on the run slice, 2026-10-24

**Mutation testing** changes the code on purpose, one small change (a **mutant**) at a
time, and runs the tests. A mutant the tests catch is **killed**. One they do not catch
**survived**. The **score** is killed over the mutants the selected tests cover. A low score
means the tests do not see the behaviour. The before arm is the slice base `1c19a500`. The
after arm is the slice branch that merged as PR #1485, at `7edc78c0` for the backend and
`d47acfb7` for the frontend.

## Backend, mutmut 3.8.0

The self-hosted runner host, `--max-children 1`, load average 15 to 59 during the runs, dedicated
test databases. Tests selected: `test_workspace_write_scoping`, `test_process_phases_api`,
`test_audit`, `test_run_origin`, `test_assay_reprocess_guard`, plus `test_run_commands` in
the after arm, where it is new. Score = killed + timeout over covered mutants.

| arm | module | killed | timeout | survived | no test | score |
|---|---|---|---|---|---|---|
| before | `api/endpoints/runs.py` | 54 | 1 | 113 | 91 | 32.7 % |
| before | `services/run_archive.py` | 32 | 0 | 17 | 0 | 65.3 % |
| before, total | | 86 | 1 | 130 | 91 | 40.1 % (87 / 217) |
| after | `api/endpoints/runs.py` | 87 | 0 | 45 | 91 | 65.9 % |
| after | `services/run_commands.py` | 361 | 0 | 148 | 0 | 70.9 % |
| after, total | | 448 | 0 | 193 | 91 | 69.9 % (448 / 641) |

The 91 uncovered mutants are the same in both arms: the run list row builder and the
bundle response class in `runs.py`, which none of the selected tests exercises.

Reading: the route module's score doubled because its handlers became thin calls into
`run_commands.py`. The 148 survivors there are the number to work down.

## Frontend, Stryker 9.0.1

`incremental` from the 2026-10-22 baseline, 60 s vitest timeout because the before arm
failed twice on the default 5 s under load above 50. After arm: 261 mutants re-tested in
2 h 38 min; before arm: 276 in 2 h 32 min. Score = killed over killed + survived + no
coverage. k/s/n = killed / survived / no coverage.

| file | before k/s/n | before | after k/s/n | after |
|---|---|---|---|---|
| `src/lib/api/endpoints/runs.ts` | 31/10/11 | 59.6 % | 38/8/11 | 66.7 % |
| `src/features/runs/hooks/use-run-detail.ts` | 90/76/0 | 54.2 % | 63/39/0 | 61.8 % |
| `src/features/runs/components/run-actions-menu.tsx` | 59/29/0 | 67.0 % | 70/18/0 | 79.5 % |
| `src/features/runs/hooks/use-run-command.ts` (new) | | | 22/6/0 | 78.6 % |
| `src/features/runs/lib/query-keys.ts` (new) | | | 10/7/0 | 58.8 % |
| `src/features/runs/lib/run-write.ts` | 6/4/0 | 60.0 % | 6/4/0 | 60.0 % |
| `src/features/runs/lib/run-data-revision-sync.ts` | 14/5/0 | 73.7 % | 14/5/0 | 73.7 % |
| `src/lib/api/client.ts` (unchanged) | 245/71/9 | 75.4 % | 245/71/9 | 75.4 % |
| slice files together | 200/124/11 | 59.7 % | 223/87/11 | 69.5 % |

Reading: `use-run-detail.ts` shrank from 166 to 102 mutants when its ETag memory and
broadcast moved into the query layer, and its score rose. The actions menu lost its write
logic to `useRunCommand` and rose from 67.0 to 79.5 %. The 7 survivors in `query-keys.ts`
are key-segment reorderings no test distinguishes.
