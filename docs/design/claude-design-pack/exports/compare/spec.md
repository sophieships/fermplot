<!-- Converted from 'Compare workspace - spec.html' (Claude Design export, project B v2, 2026-08-25). The HTML is canonical; this file exists so the spec can be attached as text. -->

fermPlot — Compare workspace · build spec

-

-

-

-

# Compare workspace — Direction C · build spec

Every value is a token or a token multiple, and every value shared with Run detail is unchanged. Sizes are CSS px at 1× (Next 15 / React 19 / Tailwind v4 with shadcn token names, Radix primitives, ECharts, TanStack Table on a semantic <table>, Tabler icons). Screens: Compare — 1440 light Grid · 1440 dark Overlay · 1440 Add runs sheet · loading · one run failed · empty · Add runs at the cap · 375 light · 375 cohort sheet.

## What changed from Run detail, and why

- Colour means the run, not the metric. A run takes a palette slot (--chart-1…8) when it enters the cohort and keeps it in its chip, in every panel, in the hover card and in the summary table. Metric chips therefore carry no swatch — they are name + unit + remove only.

- The cohort strip is the legend. It replaces the July reference’s fixed right-hand run rail, so the panel grid keeps the full content width at every breakpoint, and it is always visible above the charts.

- Two panel columns, not three. Six overlaid series need horizontal room: panel 568 / plot 508 × 150 at 1440. Panel chrome, plot height, axis band, gutter, stroke weights and footnote type are identical to Run detail.

- Event rules become one cohort band per event. Six runs induced at different times would be six orange rules per panel; instead each event is a band spanning the cohort’s min–max for that event (--event 6% fill, 1px leading edge, one rotated label). Phase bands are dropped in Compare — phase boundaries differ per run.

- Downsampling stays a footnote (“showing 800 of 5,214 points per run · extrema preserved”). Only conditions that span panels are banners: a run that failed to load, never a rendering fact.

## Type — the same four sizes; nothing here invents a fifth

| Role | Token | Size / weight | Applied to |
|---|---|---|---|
| Page title | --text-hero | 30 / 600, −0.015em | “Compare” — Geist, never mono |
| UI body | --text-body | 14 / 400 | Nav items, sheet rows, menu items, table cells, empty-state sentence |
| UI emphasis | --text-body | 14 / 500 | Panel titles, buttons, card titles, run names in the sheet and the table |
| Caption | --text-caption | 12 / 400–500 | Fact row, run chips, metric chips, presets, segmented controls, panel footnote, event labels, cap line, table headers, column aggregation (“· last”) |
| Mono run | --text-mono | 13 / 400, tabular | Durations, hover-card values, table numbers, cursor t |
| Mono caption | --text-caption | 12 / 400, tabular | Units in panel titles, chips and table headers; axis ticks; counts inside sentences |

Units live in the panel title and in the table header — never per cell, never on the axis. A metric column header is metric · mono unit · aggregation, the same naming the add-column picker and the filter chips use (“Titer g/L · last”, “VCD 10⁶ cells/mL · max”, “Viability % · min”). pH and RQ carry no unit and show none. Sentence case everywhere.

## Spacing — 4px base grid

| Slot | px |
|---|---|
| Page padding (≥1024) | 20 / 24 / 24 |
| Page padding (375) | 20 / 16 / 24 |
| Title → fact row | 7 |
| Fact row → Runs/Metrics/Window | 13 |
| Header → cohort strip | 16 |
| Cohort strip → banner (when shown) | 12 |
| Slot | px |
| Cohort strip → metric chips | 12 |
| Metric chips → control row | 12 |
| Control row → panel grid | 16 |
| Panel grid gap (row and column) | 16 |
| Grid → axis footnote | 12 |
| Axis footnote → summary table | 16 |

## Panel geometry — 2 columns at 1440 and 1024 · 1 at 375

| Width | Chrome | Content | Cols | Panel | Plot | Panel height |
|---|---|---|---|---|---|---|
| 1440 | Sidebar 240 | 1152 | 2 | 568 | 508 × 150 | 240 |
| 1024 | Icon rail 56 | 920 | 2 | 452 | 392 × 150 | 240 |
| 375 | Off-canvas sheet | 343 | 1 | 343 | 283 × 150 | 240 |
| 1440 · Overlay | Sidebar 240 | 1152 | 1 | 1152 | 1058 × 250 | 340 |

A grid row equalises to 258 where a footnote runs to two lines (the VCD panel names the run excluded by strict units). Skeleton panels use the identical geometry, so nothing reflows when data arrives.

| Panel part | px |
|---|---|
| Card padding | 10 / 12 |
| Header row height | 24 |
| Swatch (chip · hover card · table) | 12 × 3, r 2 |
| Y-axis gutter (Overlay: both sides) | 34 |
| Plot height / x-axis band | 150 / 18 |
| Series stroke / grid / axis line | 1.5 / 1 / 1 |
| Assay marker (good / suspect) | r 2.6 filled / r 3.2 hollow |
| Cursor line / dot per run / t-chip | 1 / r 3 / 42 × 15 |
| Event band fill / leading edge | --event 6% / 1 |
| Per-panel menu button / menu | 24 × 24 / w 172, item 30 |
| Control | px |
| Run chip (cohort strip) | h 26 · pad 0 4 0 8 · gap 7 · r 4 |
| Metric chip (no swatch) | h 26 · pad 0 4 0 8 · gap 6 · r 4 |
| Chip remove (×) | 18 × 18 · r 3 · icon 12 |
| Add runs / Add metric (dashed) | h 26 · pad 0 8 · r 4 |
| Segmented (preset · units · layout) | h 30 outer · 24 inner · r 6/4 |
| Alignment select | h 30 · pad 0 8 · r 6 |
| Buttons | sm 28 · md 32 (header) · lg 36 |
| Hover card | w 304 · row 21 · pad 7 9 8 |
| Add runs sheet / result row | w 400 · row 50 |
| Cohort sheet (375) / row | w 343 · row 50 |
| Table header / row / cell padding | 30 / 33 / 6 × 10 |
| Add column (dashed) | h 24 · pad 0 7 · r 4 |

## Colour — the run’s slot

| Slot | Run | Experiment · site | Duration |
|---|---|---|---|
| --chart-1 | fp-mab-411_singapore_1000 | FP-MAB-411 · Singapore MSAT | 13 d 0 h |
| --chart-2 | fp-mab-411_singapore_1001 | FP-MAB-411 · Singapore MSAT | 13 d 0 h |
| --chart-3 | fp-mab-412_singapore_1000 | FP-MAB-412 · Singapore MSAT | 12 d 0 h |
| --chart-4 | fp-mab-402_utrecht_1000 | FP-MAB-402 · Utrecht PD | 14 d 0 h |
| --chart-5 | fp-mab-402_utrecht_1001 | FP-MAB-402 · Utrecht PD · aborted | 9 d 0 h |
| --chart-6 | fp-mab-415_utrecht_1000 | FP-MAB-415 · Utrecht PD | 13 d 0 h |

Slots are assigned on entry, never by identity across cohorts, and are freed when a run is removed — a re-added run takes the next free slot. --chart-4 is 3.2:1 on white, which is why a legend (the cohort strip) is mandatory and never optional. Runs 7–12 continue --chart-7, --chart-8, then the same eight at 1.5px dashed 6 3, with the dash stated in the chip.

## Tokens by element

| Element | Tokens |
|---|---|
| App background / page canvas | --background |
| Sidebar / rail | --sidebar, --sidebar-border, --sidebar-foreground; active --sidebar-accent + --sidebar-accent-foreground |
| Top bar | --card bg, --border bottom; search field --input on --background; ⌘K hint --muted-foreground |
| Page title / fact row / meta | --foreground; captions --muted-foreground; separators --muted-foreground 55% |
| Add runs (primary) / Export bundle (secondary) / overflow (ghost) | --primary/--primary-foreground · --secondary/--secondary-foreground + --border · transparent → --accent |
| Run chip | --card on --border; name --foreground; swatch --chart-1…8; failed run: dashed --border, name --muted-foreground, glyph --error |
| Metric chip | --card on --border; label --foreground; unit mono --muted-foreground; no swatch |
| Add runs / Add metric / Add column (dashed = add) | border dashed --border → --primary on hover; label --primary; hover bg --accent |
| Segmented + alignment select | --card on --border; selected --accent/--accent-foreground; select border --input |
| Panel card | --card, 1px --border, --radius-lg (8) |
| Grid / axis rule / tick labels | --chart-grid / --border / --chart-axis (both Overlay axes use --chart-axis — an axis is never coloured, because colour is the run) |
| Series | --chart-1…8 by cohort slot; Overlay second metric = same colour, dashed 3 2.5 |
| Event band + label | --event 6% fill, 1px --event leading edge, label 12px sans rotated 90° |
| Linked cursor + t chip | --primary line and chip, --primary-foreground text, one dot per run ringed --card |
| Hover card | --popover/--popover-foreground, --border, shadow --foreground 12%, --radius-md |
| Quality glyphs | ✓ --quality-good · ! --quality-suspect · ✕ --quality-bad (mono 700, glyph + label, never colour alone) |
| Summary table | card --card/--border; header 12px --muted-foreground; sticky first column --card + 1px --border right edge; row hover --accent; numbers tabular right-aligned |
| Sheet (Add runs, Cohort) | --card on --border, scrim flat navy rgba(15,23,32,.35), shadow --foreground 18% |
| Cap line | --warning on --warning-bg, border --warning 40% — a limit, not an error, and never orange |
| Failed-run banner | --error on --error-bg, border --error 40%; Retry run = secondary button |
| Skeleton blocks | --muted, r 4 (plot block --muted 62%) — static, no pulse |
| Empty state | --card, dashed --border, icon + sentence --muted-foreground, action --primary |
| Focus (all interactive) | 2px --ring outline, offset 2 (fields: 2px --ring 25% ring shadow) |
| Motion | 120ms ease on background / border / colour only |

Orange budget on this screen: event bands and their labels. Nothing else — the header carries no orange, and the reserved --cta stays unspent, because Compare has no campaign action.

## Parts — what an engineer builds each thing from

| Screen element | Part |
|---|---|
| Sidebar, icon rail, 375 off-canvas nav | shadcn Sidebar (Radix Collapsible for Analytics; Radix Dialog-based Sheet at 375) |
| Breadcrumb, ⌘K search | shadcn Breadcrumb · shadcn Command (cmdk) in Radix Dialog |
| Cohort strip | Radix ToggleGroup (multiple) of DS Badge-style run chips; each × is a button inside the chip, not a nested toggle |
| Add runs / Cohort sheets | DS Sheet (Radix Dialog, side right, 400 / 343) — search is DS Input, filters are Radix DropdownMenu triggers, rows are DS Checkbox + DS Badge, list is shadcn Command for keyboard search |
| Metric chip bar + Add metric | DS ChipBar · Radix Popover + shadcn Command (CommandInput / CommandGroup per family / CommandItem) + DS Checkbox |
| Preset · Units · Layout switches | Radix ToggleGroup (single) → DS Segmented |
| Alignment (inoculation / induction / clock time) | Radix Select — three named options, not a toggle group |
| Units explanation | DS Tooltip on a ghost icon button (Radix Tooltip); the strict/warn consequence is also written in the affected panel’s footnote |
| Panel | shadcn Card + one ECharts instance, all runs as series; shared axisPointer group gives the linked cursor |
| Per-panel menu (Export PNG · Export CSV, 6 runs · View as table) | Radix DropdownMenu; “View as table” opens a Sheet with TanStack Table (DS Th/Td) |
| Hover card | ECharts tooltip formatter rendering DS HoverCard markup (Radix HoverCard for the keyboard path) |
| Summary table | TanStack Table on a semantic <table> with DS Th/Td; column pinning for the run column; sorting on every numeric column; the container scrolls, the page never does |
| Add column | Radix Popover + shadcn Command — metric, then aggregation (Last / Max / Min / Mean / At t) |
| Loading / empty | DS SkeletonPanel in the real grid · DS EmptyState + a recent-cohorts Card |
| Icons | @tabler/icons-react, inline SVG, stroke 1.75–2 |

## Behaviour the screens assert

- Cohort — 6 runs across two sites, cap 12. Each run holds its slot colour in the chip, every panel, the hover card and the table. Removing a run frees the slot; the cap is stated in the strip (“6 of 12 runs · colour is the run”) and in the sheet, and is never a hard stop: at 12 of 12 the result list stays live and adding asks which run to drop.

- Default view — Growth preset (viable cell density, viability, titer, IVCD), Grid layout, Align to inoculation, strict units. “Show all 23 metrics” is opt-in on Run detail and stays opt-in here.

- Shared x — elapsed hours from inoculation, one domain 0–336 h on every panel (the cohort’s longest run); each run’s line simply stops at its own duration. “Clock time” is a label swap, never a second axis; “Align to induction” re-zeroes each run at its own induction and collapses the induction band to a single rule at t = 0.

- Shared y per metric — one domain per metric across the cohort, so panels are comparable run to run; the domain is the union of the plotted runs, rounded to the tick step.

- Linked cursor — one t for all panels, a mono t chip on each x-axis, one hover card on the panel under the pointer listing every run at that t with unit and quality glyph.

- Unit reconciliation — strict plots only runs whose stored unit matches the panel and names the excluded run in that panel’s footnote and in its table cell (“cells/mL”, never a bare dash); warn converts where a conversion exists and marks the converted series. Stored values never change.

- Downsampling is a footnote — “showing 800 of 5,214 points per run · extrema preserved”; assay panels say “offline, no downsampling”. Never a banner.

- Overlay — one chart, one axis group, two y-axes maximum: colour stays the run, line style separates the metric, and the footnote names the metrics that stay behind in Grid view.

- Loading — the skeleton is the real grid: same columns, gaps and panel heights, static, no pulse.

- One run failed — a banner above the grid names the run and counts what rendered (“5 of 6 runs are plotted”) with Retry run; its chip goes dashed with an error glyph; its table cells read “not loaded”; every other run keeps rendering.

- Empty — “Pick 2–12 runs to compare”, one sentence, one action, then recent cohorts, which restore runs, metrics and alignment together.

- 375 — the cohort strip becomes a Sheet behind a trigger that still shows the six slot colours; Add stays visible in the header (no fixed overlay); panels stack one per row at the same 150px plot height; chip and preset rows scroll inside their own containers; the summary table scrolls in its container with the run column pinned. No horizontal page scroll at any width.

- Accessibility — every status and quality is glyph + label; each panel exposes a text summary and “View as table”; the cursor is keyboard-driven (← → steps t, ⇧ jumps to the next event band); 2px --ring focus on every control; 200% zoom drops to one panel column; reduced motion is already satisfied — nothing animates but colour.

## A cohort strip, not a right rail

The July reference kept runs in a fixed 300px right rail. At 1440 that rail costs the grid a whole panel column, and at 1024 it costs the grid entirely — for a control that is used in bursts (build the cohort, then read the charts for minutes) but priced continuously. The strip inverts that: the run list becomes the legend, one 26px row of chips that already has to be on screen for colour to be readable, and the act of adding runs — search, filters, statuses, the cap — moves into a Sheet that opens over the grid and closes again. Removing a run stays one click, where it was in the rail.

Two things follow. The panel grid keeps the full 1152 content width at 1440 and stays two columns at 1024, so a cohort of six is legible at both widths. And the cap becomes explainable in place: the strip states 6 of 12, the sheet states the consequence in words, and “Add runs” is the same primary action in the header, in the strip, in the empty state and at 375.
