# Performance scripts

Scripts for measuring bundle size, network behaviour and page timing before and after a
change. Output goes to `results/` (gitignored). Run them from `frontend/`.

| Script | Entry point | Use |
| --- | --- | --- |
| `bun run perf` | `production-analysis.ts` | Builds a production bundle and measures it. Use this for any decision about a change's performance cost. |
| `bun run perf:dev` | `run-test.ts` | Same measurements against the dev server. Quick screen for large regressions only; dev builds are unoptimised. |
| `bun run perf:compare` | `compare-with-main.ts` | `perf:dev` on the current branch and on `main`, side by side. |
| `bun run perf:verify` | `verify-branch-state.ts` | Checks the branch state and result files before a comparison. |

Other entry points, run with `bunx tsx scripts/performance/<name>.ts`: `compare-branches.ts`
(generic two-branch comparison), `compare-latest.ts` (latest result per branch),
`three-way-comparison.ts` (baseline, main, feature), `verify-results.ts` (validate result
files), `compare.ts` (older error-boundary comparison). `test-runner.ts` and `types.ts` are
shared code.

Limitation: `production-analysis.ts` approximates LCP from navigation timing and reports
CLS and FID as zero. Its numbers show regressions between two builds; they are not Core Web
Vitals or Lighthouse measurements.
