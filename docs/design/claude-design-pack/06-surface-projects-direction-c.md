# 06 — Claude Design surface projects (Direction C), run in parallel with PR 1

Decided 2026-08-25, sequencing and attachments revised the same day. Supersedes the
direction-picking step and the per-surface prompts in `03-screen-briefs.md` for the three
surfaces below (the other surfaces in 03 are still valid later), and supersedes
`01-design-system-setup.md` for creating the design system. Run this **now**, in parallel
with #564–#567 — it consumes the token file and screenshots, not the code, and Claude Design
turnaround is the long pole for #568–#570.

## Sequence (four separate Claude Design projects, in this order)

| Step | Where | What | Blocks |
|---|---|---|---|
| 1 | Design systems → New | **Foundations only**: tokens + teal marks. Publish. | 2 |
| 2 | Project A | Run detail, to a first *accepted* generation. Export. | 3 |
| 3 | The design system | Add the components A settled (chart frame, panel, chip, hover card, page header, empty state, skeleton). Publish. | 4 |
| 4 | Projects B ∥ C | Compare and Runs list **in parallel**, each with A's export attached. | — |

Why this shape and not another:

- **Design system before A, not after.** The palette, type, radius, status/quality mapping
  and the orange rules are *already decided and validated* (`tokens/hybrid-instrument-theme.css`,
  2026-08-25). Without a published system, A invents colours — the documented drift mode
  ("colours that exist in no design system") — and its output then has to be re-skinned.
  Projects inherit the design system **at creation**, so it must be Published before A's
  project is created.
- **But foundations only.** The concern that a design system fixates Claude Design on what
  exists is real, and the fix is to control *what goes into it*: tokens and rules (decided),
  **not** layouts, chart frames, panels or screenshots of the current product (open — A's job).
  That is why the earlier plan's current-product screenshots and the Desktop specimens page
  (`C - Hybrid Instrument.dc.html`) are **not** attached: the specimens are mini-mockups of a
  sidebar, a runs table and a chart frame, i.e. prior answers to exactly the questions A is
  supposed to answer better. The type pairing and chip mapping they carried are already in the
  CSS file. (The page also carries the *failed* 4×2 chart palette; not attaching it removes that
  conflict too.)
- **A alone, then promote, then B ∥ C.** B and C say "same visual system as the Run detail".
  A fresh project has never seen A, so that sentence is empty unless A's export is attached
  *and* A's component decisions are in the design system. Step 3 is where the system gains
  its component layer — after the best design has been found, not before.
- **Separate projects, never one thread.** Context drift is the dominant quality failure in
  every report; one project per surface is the reset mechanism. Create B and C **after** step 3
  is published so they inherit the components.
- **Model: Opus 5** in all four. Template: UI mockup for A/B/C. Never switch models
  mid-project.

Save every export under `docs/design/claude-design-pack/exports/<surface>/`
(`run-detail/`, `compare/`, `runs-list/`) — that is what gets attached to #568–#570.

## Step 1 — design system: foundations only

**Design systems → New design system.** Attach exactly three files:

1. `tokens/hybrid-instrument-theme.css` — **the validated copy in this folder**, not the
   Desktop original (its chart palette failed CVD validation and was replaced; `--brand` was
   added).
2. `brand/fermplot-mark-c.svg` and `brand/fermplot-mark-c-dark.svg` — the #562 geometry
   recoloured for Direction C (accent `#1d6b62` / `#4fb3a0`, vessel `#283749` / `#dce5ea`).
   Do **not** attach `fermplot-mark.svg` / `fermplot-mark-dark.svg` (their accent is hardcoded
   iris purple `#5b50e6` — only the React component reads `--brand`) or `fermplot_logo.png`
   (the old illustration).

No screenshots, no Desktop `.dc.html`, no GitHub link. Prompt:

```
Company: fermPlot — "bioprocess data, plotted." A web app where bioprocess scientists and
technicians upload bioreactor/AMBR CSV exports and get time-series plots, run-to-run
comparison, curated measurements with quality flags, and exportable bundles. Wordmark is
always "fermPlot" (lowercase f, capital P). Users read dozens of runs a day at a large
monitor; they trust numbers, units and provenance and distrust anything that looks like a
marketing dashboard.

Build this design system as Direction C "Hybrid Instrument" from the attached token file,
which is the single source of truth — keep every shadcn token name, take every value from
the file, add nothing. The attached SVGs are the product mark (light and dark); its accent
is --brand, which equals --primary.

Colour rules: --primary teal is every piece of interactive chrome. --event / --cta orange
appear only as run-event markers, phase markers and at most one primary CTA per screen —
never a warning; warning is --warning amber. Neutrals are navy-biased, never chroma-zero
grey. The chart palette in the file is validated and final: 8 slots assigned by order
within a chart, never by entity identity; direct labels or a legend are always present;
accent colours never appear as chart series.

Type: Geist (UI 400/500, display 600), JetBrains Mono for IDs, hashes and units; tabular
numerals on every numeric column. Body 14px, captions 12px, hero numbers 30px.
Icons: Tabler only. Radius 0.5rem. Borders carry structure; shadows minimal; no gradients.
Produce both themes; default is system.

Status chips: draft (neutral, dashed border), pending (warning), running (status-running),
completed (success), failed (error), aborted (status-aborted brick), archived (neutral,
solid). Quality chips always glyph + label (✓ good, ! suspect, ✕ bad).

Scope — this is deliberately a FOUNDATIONS system. Define only atomic parts: Button
(primary / secondary / ghost / destructive, 3 sizes), Badge (the status, quality, validation
info/warn/error and stale variants above), Input, Select, Checkbox, Tabs, Tooltip, Sheet vs
Dialog rules, and table cell typography (dense, tabular, unit in the header). Do NOT design
page layouts, a sidebar, a page header, a chart frame, a metric panel, KPI tiles, empty
states or example screens — those are being decided in the surface projects and will be
added to this system afterwards. Do not reference or reconstruct the current product.
Deliver a one-page "how to use" note with every token name spelled out.
```

Validate per `01-design-system-setup.md` → "Validate the generated system" (font swap,
Lucide→Tabler, radius, shadow, token names), then flip **Published**.

## Step 2 — Project A: Run detail — `/runs/[id]` (unblocks #568)

New project, Opus 5, UI mockup. Paste `02-master-brief.md` (with its final "ask me
questions" paragraph — A is the one place questions are worth it), then the block below.

Attach exactly four: `reference/july-2026-layout-reference/02-run-detail.jpg` (layout to
keep), `screens/03d-run-data-chart.png` (what to replace), `screens/03a-run-overview-top.png`
(current header and tabs), `screens/03k-run-events-tab.png` (the run's real four events —
the data the orange markers come from).

```
Design the Run detail page in Direction C. Keep the STRUCTURE of the attached July
layout reference (02-run-detail.jpg) — metric chips above a grid of single-metric panels,
each with its own y-axis and unit — and re-skin it completely in this design system. Only
the reference's composition survives: its purple accent, palette, mark, sidebar entries
and its "Analyze" button are dead. The sidebar and page actions come from the project
context above, not from the reference. The two beta screenshots show the current product,
which is the look we are leaving; take page structure from them, nothing else.

Run: "fp-mab-411_singapore_1000", completed, CHO-DG44, FP-MAB-411, Singapore MSAT, 2 L,
13 d, 23 metrics, 4 events (inoculation 0 h, feed start 48 h, induction 72 h, harvest
312 h), phases batch 0–72 h, production 72–312 h.

Required:
- Header: run name as title, status chip, compact fact row (experiment · program · site ·
  scale · organism), Started / Ended / Duration, actions Compare (teal) and Export bundle
  (secondary), overflow (Rename, Archive — Archive asks for a reason inline, not in a
  separate dialog). No orange in the header.
- Data tab: chip bar (swatch · metric · [unit] · ×) + "Add metric" + presets Growth ·
  Metabolites · Process · Gases · Custom, "Show all" as opt-in. Default = Growth preset,
  3–5 panels. Show the Add metric picker OPEN in one state: searchable, grouped by metric
  family, unit beside each metric. Panels: one metric each, own y-axis with unit in the
  title, shared x (elapsed hours from inoculation; Clock time toggle), linked cursor shown
  on every panel at the same t, events as orange vertical markers with labels on every
  panel, phases as faint bands, assay points as discrete markers on the matching panel, a
  quiet downsampling footnote "showing 800 of 5,214 points · extrema preserved". Panels/
  Overlay toggle; Overlay is limited to one axis group (≤ 2 y-axes) and says so. Each panel
  has a per-panel menu with "Export PNG" and "View as table". 3 columns at 1440, 2 at
  1024, 1 at 375.
- Hover card: t = 186.0 h, then one row per series: swatch, metric, value with unit
  (tabular), quality glyph.
- Secondary information: tabs Overview · Analysis · Assays · Quality · Mappings · Events
  (argue for a right inspector instead only if it is clearly better; pick one).
- States: skeleton that matches the panel grid; "no measurements yet" empty state (icon +
  heading + one sentence + one action); one panel in a failed state with retry while the
  others render.
- Show: 1440 light, 1440 dark, 1024 light, 375 light. Name every shadcn/Radix part you use.
Deliver, in addition to the screens: a one-page spec listing type sizes, spacing, panel
dimensions, chip dimensions, and the exact tokens used for every element.
```

When A is accepted: export the `.dc.html` and PNGs to `exports/run-detail/`, name the
1440-light PNG `run-detail-1440-light.png`, and save the one-page spec as
`exports/run-detail/spec.md`.

## Step 3 — design system: add A's components

Open the design system, attach `exports/run-detail/run-detail.dc.html` and
`exports/run-detail/spec.md`, and prompt:

```
Add these components from the attached accepted Run detail design, taking every
dimension, spacing and token from the attached spec — change no token values: chart
frame (axis, grid, unit-in-title, legend/direct-label rule, event marker, phase band,
downsampling footnote), metric panel, metric chip and chip bar, preset selector, hover
card, page header (title · status chip · fact row · actions), empty state, skeleton.
Record the rules the design established (what goes in a panel title, where units live,
when a footnote vs a banner) as usage notes.
```

Publish again. Only now create B and C.

## Step 4 — Projects B ∥ C (parallel, separate projects)

Each: new project, Opus 5, UI mockup. Paste `02-master-brief.md` with the **B/C
replacement** for its final paragraph (no questions; assumptions stated), then the block.
Attach exactly four files each — A's export counts as one.

### B. Compare — `/analytics/compare` (unblocks #569)

Attach: `exports/run-detail/run-detail.dc.html`,
`reference/july-2026-layout-reference/03-compare.jpg` (layout to keep),
`screens/05b-compare-overlay-absolute.png`, `screens/05e-compare-grid-view.png`.
(`05a` dropped — the empty state is fully specified below.)

```
The attached run-detail.dc.html is the accepted Run detail design: reuse its chart frame,
metric panel, chip bar, presets and hover card exactly — same colours, type, spacing,
panel dimensions. Design the Compare workspace in Direction C, keeping the STRUCTURE of
the July reference (03-compare.jpg): metric chips → one panel per metric with runs
overlaid → run legend colour-keyed → summary table with the same colour dots — but
replace its fixed right-hand run rail with a cohort strip of run chips above the charts
plus an "Add runs" sheet. Only the reference's composition survives; its purple accent,
palette, mark and sidebar entries are dead — sidebar and page actions come from the
project context above. The two beta screenshots are the current product, the look we are
leaving.

Cohort: 6 runs across two sites, cap 12. Controls: metric chips + the same presets as Run
detail; Overlay ⇄ Grid (Grid default); alignment named by meaning — "Align to inoculation"
(default) / "Align to induction" / "Clock time"; unit reconciliation strict/warn as a small
explained control. Grid: one panel per metric, all runs overlaid, shared y-scale per
metric, linked cursor, title = metric · unit · n runs, per-panel export. Overlay: one chart,
one axis group. Run colour is the run's slot and is identical in chip, legend, every panel
and the table. Downsampling is a footnote in the chart frame, never a banner. Summary table:
run (dot + name), experiment, duration, then aggregation columns "Titer [g/L] (Last)",
"VCD [10⁶ cells/mL] (Max)" via an add-column picker; sticky first column; scrolls inside
its container.
Show the "Add runs" sheet OPEN in one state: search + the same filter chips as the Runs
list, a result list with status chips, and the cap explained inline ("12 of 12 — remove a
run to add another"), never a hard stop.
States: empty ("Pick 2–12 runs to compare" + recent cohorts), loading skeleton, one run
failed to load while the others render.
Show: 1440 light, 1440 dark, 375 light (cohort becomes a sheet, panels stack). Name every
shadcn/Radix part. Deliver the same one-page spec as Run detail.
```

### C. Runs list — `/runs` (unblocks #570)

Attach: `exports/run-detail/run-detail.dc.html`,
`reference/july-2026-layout-reference/01-runs.jpg` (layout to keep),
`screens/02-runs-list.png`, `screens/02c-runs-search-filtered.png`.
(`16` dropped — both empty states are fully specified below.)

```
The attached run-detail.dc.html is the accepted Run detail design: reuse its page header,
status and quality chips, type and spacing exactly. Design the Runs library in Direction C,
keeping the STRUCTURE of the July reference (01-runs.jpg): a filter-chip row (attribute ·
operator · value, removable, "+ Filter", "Clear all"), grouped rows with counts, an
add-column metric picker with type icons, right-aligned tabular numerics. Only the
reference's composition survives; its purple accent, palette, mark, sidebar entries and
"Analyze" button are dead — sidebar and page actions come from the project context above.
The two beta screenshots are the current product, the look we are leaving.

The table is a semantic HTML table (TanStack), not AG Grid: sortable column headers with a
visible sort state, a pinned checkbox column, sticky header, density toggle (comfortable
38 px / compact 28 px rows). 1,010 runs, 50 per page, grouped by Experiment. Columns: run
(name; program · site as a muted second line in comfortable only), status chip (show all 7
statuses across the rows), quality summary ("2 suspect · 0 bad" with glyphs), 40 px
sparkline of the headline metric, start (human date, ISO on hover), duration, then two
added metric columns "Titer [g/L] (Last)" and "VCD [10⁶ cells/mL] (Max)". Row hover
reveals "Open · Compare". Multi-select → sticky bar: Compare (max 12) · Export CSV ·
Archive (admin). Page header with the single orange CTA "Upload".
States: no runs at all (three-step onboarding: Upload a CSV → Review mappings → Plot,
compare, analyse), no matches (one line + Clear filters), loading skeleton.
Show: 1440 light, 1440 dark, 1024 light, 375 light. Name every shadcn/Radix part. Deliver
the same one-page spec.
```

## What to bring back for each surface (attach to #568 / #569 / #570)

1. The `.dc.html` export and PNGs at every requested width/theme, under `exports/<surface>/`.
2. The one-page spec (type sizes, spacing, dimensions, tokens per element) as `spec.md`.
3. The component list naming shadcn/Radix parts.
4. Any place the design deviates from the issue's "Target" section, stated explicitly, so the
   implementing agent knows the design wins.

Then remove `needs-design` / `status:blocked` from the issue and add `agent-ready`.

## Iteration rules

Same as `03-screen-briefs.md` → "Iteration rules": numbers not vibes, fence small changes,
duplicate the project after three misses, paste output back with "wanted vs produced".
Systemic misses (a colour off-token, a chip drawn wrong, a font swapped) get fixed in the
design system's notes, not in a comment — a comment fixes one generation, the system fixes
every later one. Do not run `/design-sync` until the redesign is in code (`00-START-HERE.md`
decision 2).
