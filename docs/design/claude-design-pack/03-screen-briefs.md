# 03 — Screen briefs, in priority order

Each is a separate Claude Design project: paste `02-master-brief.md`, then the block below, attach only the listed screenshots (2–4), set model to Opus 5, template **UI mockup**. Get the first screen fully right (type, colour, chart frame, density) before opening the next project, then say *"same visual system as the Run detail — same colours, type, spacing, chart frame."*

Before any of these, run one **Color + type pairing** project: *"Three genuinely different directions for fermPlot, each named on an axis I can state: (A) 'Instrument' — cool, precise, navy/aqua, mono-heavy data; (B) 'Lab notebook' — warmer neutrals, humanist sans, aqua as ink; (C) 'Control room' — dark-first, dense, orange event markers. Show each as a palette, a type specimen with tabular numbers and units, one KPI tile and one chart frame."* Pick one. Don't accept five shades of one idea.

---

## 1. Run detail — the hero surface (`/runs/[id]`)
Attach: `03a-run-overview-top.png`, `03c-run-data-tab-variables.png`, `03d-run-data-chart.png`, `03i-run-quality-tab.png`

```
Design the Run detail page for run "fp-mab-411_singapore_1000" (completed, CHO-DG44,
FP-MAB-411, Singapore MSAT, 2 L, 13 d, 23 metrics, 4 events: inoculation 0 h, feed start
48 h, induction 72 h, harvest 312 h).

Today it is 7 tabs (Overview · Data · Analysis · Assays · Quality · Mappings · Events) and
the Data tab checks all 23 variables by default: a 350 px wall of checkboxes above a
20-series chart on 5 axes with mixed units, four stacked right-hand axes eating 30% of the
plot, a one-row legend with a "1/33" pager, and no measurements table. Quality asks the
user to paste "UUIDs separated by commas". Fix all of that.

Required:
- Header: run name as the page title, status chip, experiment/program/site/scale/organism
  as a compact fact row, Started/Ended/Duration, primary actions (Compare, Export bundle),
  overflow (Rename, Archive with the reason shown inline as a disabled-state hint, not
  buried in body text).
- The chart is the page. Default to a curated subset: 3–5 series in ONE axis group
  (e.g. VCD, viability, titer) with presets — Growth · Metabolites · Process · Gases ·
  Custom — and "show all" as an opt-in. Max two y-axes visible; further axis groups become
  small multiples stacked under the main chart with a shared, linked x-axis.
- Events and phases drawn on the chart as orange vertical markers with labels; phases as
  faint bands. Hover shows time, value, unit, quality for every visible series.
- Range brush, zoom reset, linear/log toggle, absolute/relative time (default relative to
  inoculation), downsampling notice as a quiet inline note, export PNG/CSV.
- A measurements table under (or beside) the chart: metric, time, value (tabular, right
  aligned), unit (typographic), quality (icon + word), flags. Row selection → a sticky
  action bar "Mark suspect · Mark invalid · Add note · Restore" that replaces the UUID box.
  Brush-select on the chart should feed the same selection.
- Secondary information (Analysis, Assays, Mappings, Events, Curation history) as tabs OR
  a right inspector — argue for one and be consistent. Empty tabs get the one empty-state
  treatment with a real next step ("Add an assay result").
- States: skeleton matching this layout, "no measurements yet" (run is pending), partial
  metric failure, 403 on curation for a viewer.
- Show desktop at 1440 and the narrow layout at 375 (variables become a sheet; the chart
  keeps one axis and drops small multiples into a swipeable stack).
```

## 2. Runs list (`/runs`)
Attach: `02-runs-list.png`, `02c-runs-search-filtered.png`, `16-runs-empty-state.png`, `15b-mobile-runs.png`

```
Design the Runs library: 1,010 runs, 50 per page, the daily work surface. Today the headers
look sortable and do nothing; the status column is a single green pill repeated 50 times;
dates are raw "2025-02-20 04:00"; there is no way to see what a run contains without
opening it.

Required: sortable columns with a visible sort state; filters as a single row (search,
status multi-select, experiment, site, program, date range) with applied filters as
removable chips and "Clear all"; group-by Experiment / Status / Site with sticky group
headers and per-group counts; a density toggle (comfortable / compact); run name as the
primary cell with program/site as a muted second line only in comfortable mode; duration
and start as human dates with the ISO on hover; a per-row quality summary (n suspect /
n bad) and a tiny 40 px sparkline of the headline metric; multi-select → Compare (max 12)
/ Export CSV / Archive (admin) in a sticky bar; row hover reveals a quick "Open · Compare"
pair. Keep the data in AG Grid terms (column defs, pinned first column, virtual rows).
Empty states: no runs at all (the onboarding three-step: Upload a CSV → Review mappings →
Plot, compare, analyse) vs "no runs match your filters" (one line + Clear filters).
Show 1440, 1024 and 375.
```

## 3. Compare (`/analytics/compare`)
Attach: `05b-compare-overlay-absolute.png`, `05e-compare-grid-view.png`, `05c-compare-series-table.png`, `05a-compare-empty-state.png`

```
Design the run comparison workspace, URL-driven (?runs=…&view=overlay|grid), cohort capped
at 12 runs. Today: a 700 px canvas beside a 360 px run picker that never collapses; an
amber "Series downsampled" banner and a permanent Retry button as the most prominent
elements; "Absolute | Relative" as an unexplained toggle defaulting to Absolute so runs
render as disconnected islands; a "Virtualized" badge exposed to users; a series table
that clips its right columns.

Required: the picker becomes a collapsible left rail or a top "cohort" strip of run chips
(colour-keyed to the series), with an "Add runs" sheet that searches all 1,010 runs and
enforces the 12 cap gracefully; view toggle Overlay ⇄ Grid; time alignment labelled by
meaning ("Align to inoculation" / "Align to induction" / "Clock time") defaulting to
inoculation; strict/warn unit reconciliation as a small explained control; metric picker
with the same presets as Run detail. Overlay: one chart, one axis group, consistent
run→colour mapping everywhere. Grid: one small multiple per metric, shared y-scale per
metric, synchronised hover/zoom, virtualised rows without layout jumps, each panel with
metric name + unit + n runs. Downsampling as a quiet footnote in the chart frame. Series
table with sticky first column and horizontal scroll inside its container. Export (PNG per
panel, CSV, bundle). Empty state: "Pick 2–12 runs to compare" with a recent-cohorts list.
Show 1440 and 375 (rail becomes a sheet; grid becomes a vertical stack).
```

## 4. Dashboard + app shell (`/`)
Attach: `01-dashboard.png`, `14g-dashboard-light-mode.png`, `14f-sidebar-collapsed.png`, `14e-user-workspace-menu.png`

```
Design the workspace home and the app shell. Today the dashboard is three KPI tiles (two
show the same number), a 14-day activity bar chart whose y-axis is scaled to 1,200 for
one populated day, a Quick Actions card, and 50% empty screen; /analytics repeats the same
tiles. Sidebar "collapse" hides navigation entirely.

Required, shell: sidebar with an icon-rail collapsed state (48 px) with tooltips, active
item styling, the "Data" group, admin-only Access Requests with its pending-count badge,
workspace switcher and role visible in the user card (workspace role and platform role
shown as two labelled facts, not a contradiction), top bar with breadcrumb, ⌘K, theme
toggle. One page-header pattern for every page (title, optional description, actions
right, optional tabs) — the app has six today.
Required, dashboard: answer "what needs my attention" — runs in progress with live status,
recent ingestions with failures first, runs with new suspect/bad flags, then recent runs
as a compact list with sparklines; KPI tiles only where the number changes (ingestions
last 7 d, running now, flagged points awaiting review). Activity chart honest to its data.
Quick actions as a small row, not a card. Customize mode (drag to reorder tiles) kept but
quiet. Show light and dark, 1440 and 375.
```

## 5. Data Library + Metrics (`/data-library`, `/data-library/metrics`)
Attach: `07a-data-library.png`, `07c-metrics-detail-selected.png`, `07b-metrics-empty-detail.png`

```
Design (a) the Data sources table — 1,020 ingestions, each with file, run, status,
step timeline, row counts, checksum — and (b) the Metrics reference: a list/detail of
standardised metric definitions (code, display name, category, default unit, valid range,
quality rules, alternative names, sub-metrics, revision history). Today the detail pane is
a blank 1100×600 card when nothing is selected, the Delete button is the heaviest element
on a reference page, and checksums wrap in body sans.
Required: master-detail with a real empty state; ingestion status as a stepper (parsed →
mapped → normalised → curated) with failures explained; checksums/IDs in mono, truncated
with copy; metric detail as definition-list typography with the valid range drawn as a
tiny number line; destructive actions demoted to the overflow with confirmation; revision
history as a compact timeline. Show 1440 and 375.
```

## 6. Upload (`/upload`)
Attach: `08-upload-dropzone.png`, `03j-run-mappings-tab.png`

```
Design the upload flow as three steps a technician can trust: Drop CSVs (multi-file,
progress, per-file validation) → Review mappings (column → metric with confidence, unit
detected vs expected, unresolved columns first, confirm-all for high confidence) → Ingest
(live stepper, then "Open run"). Today the page is a dropzone and a "Recent uploads" table
with the left 50% of the screen used. Keep the mappings table's semantics (resolver
method, confidence, candidates, confirmation state) but make confidence visual and units
typographic. Show 1440 and 375.
```

## 7. Auth (`/login`, `/request-access`, `/forgot-password`, `/invite/accept`)
Attach: `13a-request-access.png`, `13c-invite-accept-invalid.png`

```
Design the four auth screens as one family: centred card on a ground that uses the brand
(the logo as an SVG, the wordmark locked up), one form per screen, clear error and success
states ("This invite no longer works" gets a next step), password reset as a two-screen
flow. Quiet, no illustration wall, no gradient. Show desktop and 375.
```

---

## Iteration rules (from the research)
- Numbers, not vibes: "reduce legend font to 12px", "axis title 11px, 80% opacity".
- Fence small changes: "change ONLY the legend — leave all other layout, spacing, fonts, sizes, positions, colours and content exactly as they are."
- Three comments that don't land → Duplicate the project and re-prompt with better inputs.
- Ask it to grade itself on Anthropic's rubric: design quality, originality (stock components fail), craft, functionality.
- Paste a screenshot of the output back with "here is what I wanted vs what you produced" when it drifts.
- Keep a middle iteration if it was better than the last.
