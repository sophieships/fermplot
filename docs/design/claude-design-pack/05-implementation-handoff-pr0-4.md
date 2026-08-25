# 05 — Implementation handoff: PR 0–4 (redesign foundation)

Paste the block below into a fresh session. It contains only the work; add your own orchestration lines.

```
Implement the fermPlot redesign foundation: GitHub issues #563, #564, #565, #566, #567 in
sophieships/fermplot-redesign (repo at ~/repos/fermplot-redesign). Each issue is a complete
spec — problem with file:line evidence, design decisions, numbered atomic commits,
verification commands and acceptance checkboxes. Work from the issues, not from memory of
the design discussion.

Order and dependencies:
- #563 (PR 0, backend decimation) — independent; touches no frontend layout. Can start now.
- #564 (PR 1, tokens/fonts/status/Alert/icons) — independent of #563. Can start now.
- #565 (PR 2, chart rules on ECharts) — after #564 merges (needs the chart tokens + Alert).
  Reads the #563 response fields when present; both fields are optional in Zod so PR 2
  works whether or not #563 has merged.
- #566 (PR 3, shell/breadcrumbs/PageHeader) — after #564. Independent of #565 and #567.
- #567 (PR 4, AG Grid → TanStack Table 9.1.2 + server sort) — after #564. Closes #560.

Read first: AGENTS.md (gates, workspace model, locked contracts, pre-user DB mode),
docs/contracts/run-data.md (for #563 — amend by appending a dated section, never edit the
original), docs/design/claude-design-pack/00-START-HERE.md, and the validated token file
docs/design/claude-design-pack/tokens/hybrid-instrument-theme.css (the source of the values
in #564; the chart palette in that file is the validated one — do not use the palette from
~/Desktop/hybrid-instrument-theme.css, which failed CVD validation).

Decisions already made — do not re-open:
- Direction C "Hybrid Instrument" tokens. Teal = all interactive chrome; orange = run
  events and at most one CTA per screen; warning is amber; accent colours never chart series.
- Keep ECharts. Do not migrate to uPlot or any other renderer.
- Chart colours by slot order within one chart, stable while shown; never by global run id.
- Runs table becomes a semantic <table> on TanStack Table 9.1.2 pinned exactly; no
  role="grid", no virtualization, no client-side filtering.
- Default theme stays "system".
- One branch and one PR per issue; conventional commits exactly as listed in the issue
  (one logical change per commit). PR body: "Closes #NNN", the verification output, and
  screenshots for anything visual (light and dark).

Gates: `make ci-frontend` for frontend PRs, `make ci-backend` + `make ci-integration` for
#563 (needs `docker compose -f docker-compose.dev.yml up -d db`, port 5532, and the two
TEST_* DSNs — see AGENTS.md). Hosted CI may be refused by the Actions spending limit; a
green local `make ci` is the merge evidence. Do not hand-roll `cd frontend && …` chains —
the Makefile is the contract.

Chrome verification: every visual PR gets the tour listed in its issue, in both themes,
against the local dev stack (see frontend/README.md / docker/README.md for ports). Do not
sign in or out of beta.fermplot.com; local only.

Definition of done per issue: every acceptance checkbox ticked in the PR body with
evidence, tests updated not deleted, no new hex literals or raw Tailwind palette classes
in product code, no TODOs left behind. When an issue's assumption turns out wrong (a
file:line moved, a field is named differently), fix the work, note it in the PR body, and
add a one-line correction comment on the issue — do not silently diverge.

After #564–#567 are merged: take four screenshots of the intermediate state (dashboard,
runs, run-detail data tab, compare — light and dark) and attach them to #568, #569, #570;
those PRs are blocked on Claude Design output and must not be started.
```
