# July 2026 layout reference — structure only

Moved here from `~/Desktop/fermplot-redesign/` on 2026-08-25. **Layout reference only.**

What survives: the composition of three screens — Runs (filter chips, grouped rows,
add-column picker), Run detail (metric chips → single-metric panel grid), Compare
(per-metric panels, colour-keyed runs, summary table). Used as the structural input to the
Claude Design projects in `../../06-surface-projects-direction-c.md` and the issues
#568–#570.

What is superseded and must not be reused: the iris-purple accent and neutrals, the
gradient mark, the chart palette, the "fixed, never themed" status colours, and the
`REDESIGN_PLAN.md` that accompanied these mockups (it assumed AG Grid re-theming, `bun`
gates and files that don't exist). Tokens and rules now live in
`../../tokens/hybrid-instrument-theme.css`; the plan lives in issues #563–#570.

Serve locally to view: `python3 -m http.server 4599` in this directory, then
`/index.html`. The `.jpg` files are 1440 px screenshots of the three screens that matter.
