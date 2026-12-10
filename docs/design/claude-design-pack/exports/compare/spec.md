<!-- Converted from 'Compare workspace - spec.html' (Claude Design export, project B v2, 2026-08-25). The HTML is canonical; this file exists so the spec can be attached as text. -->

# Compare workspace — Direction C · build spec

Every value is a token or a token multiple. Compare keeps every value it shares with Run detail. Sizes use CSS px at 1×. The app uses Next 15, React 19, Tailwind v4 with shadcn token names and Radix primitives. It uses ECharts, TanStack Table on a semantic <table> and Tabler icons.

The Compare screens show light Grid, dark Overlay and the Add runs sheet at 1440. They show loading, one failed run, an empty cohort and Add runs at the cap. At 375 they show the light theme and the cohort sheet.

## What changed from Run detail, and why

- Color identifies the run. A run takes a palette slot (--chart-1…8) when it enters the cohort. Its chip, every panel, the hover card and the summary table use that slot. Metric chips show only the name, unit and remove control.

- The cohort strip is the legend. It replaces the July reference’s fixed right-hand run rail. The grid keeps the full content width at every breakpoint. The strip is always visible above the charts.

- Compare uses two panel columns in place of three. Six overlaid series need horizontal space. At 1440 the panel is 568 wide and the plot is 508 × 150. Panel controls, plot height, axis band, gutter, stroke weights and footnote type match Run detail.

- With individual event lines, six runs each with a different induction time would show six orange lines per panel. Compare uses one cohort band per event. The band spans the cohort’s earliest to latest times for that event. It uses --event at 6% fill, a 1px leading edge and one rotated label. Compare omits phase bands because phase boundaries differ by run.

- Downsampling stays in a footnote (“showing 800 of 5,214 points per run · extrema preserved”). Use banners only for conditions that span panels, such as a run that failed to load. Keep rendering facts out of banners.

## Type — the same four sizes; nothing here invents a fifth

| Role | Token | Size / weight | Applied to |
|---|---|---|---|
| Page title | --text-hero | 30 / 600, −0.015em | “Compare” — Geist, never mono |
| UI body | --text-body | 14 / 400 | Nav items, sheet rows, menu items, table cells, empty-state sentence |
| UI emphasis | --text-body | 14 / 500 | Panel titles, buttons, card titles, run names in the sheet and the table |
| Caption | --text-caption | 12 / 400–500 | Fact row, run chips, metric chips, presets, segmented controls, panel footnote, event labels, cap line, table headers, column aggregation (“· last”) |
| Mono run | --text-mono | 13 / 400, tabular | Durations, hover-card values, table numbers, cursor t |
| Mono caption | --text-caption | 12 / 400, tabular | Units in panel titles, chips and table headers; axis ticks; counts inside sentences |

Show units in panel titles and table headers. Omit units from individual cells and axes. A metric column header gives the metric, mono unit and aggregation in that order. The add-column picker and filter chips use the same names. Examples are “Titer g/L · last”, “VCD 10⁶ cells/mL · max” and “Viability % · min”.

pH and RQ have no units. Show none for either metric. Use sentence case everywhere.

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

All panels in a grid row take height 258 when a footnote takes two lines. The VCD panel gives an example by naming the run that strict units exclude. Skeleton panels use the same geometry, so nothing reflows when data arrives.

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

## Color — the run’s slot

| Slot | Run | Experiment · site | Duration |
|---|---|---|---|
| --chart-1 | fp-mab-411_singapore_1000 | FP-MAB-411 · Singapore MSAT | 13 d 0 h |
| --chart-2 | fp-mab-411_singapore_1001 | FP-MAB-411 · Singapore MSAT | 13 d 0 h |
| --chart-3 | fp-mab-412_singapore_1000 | FP-MAB-412 · Singapore MSAT | 12 d 0 h |
| --chart-4 | fp-mab-402_utrecht_1000 | FP-MAB-402 · Utrecht PD | 14 d 0 h |
| --chart-5 | fp-mab-402_utrecht_1001 | FP-MAB-402 · Utrecht PD · aborted | 9 d 0 h |
| --chart-6 | fp-mab-415_utrecht_1000 | FP-MAB-415 · Utrecht PD | 13 d 0 h |

Compare assigns a slot when a run enters the cohort. Run identity across cohorts plays no part. Removing a run frees its slot. A run takes the next free slot when it rejoins. The --chart-4 slot has 3.2:1 contrast on white, so the cohort strip is mandatory as a legend.

Runs 7–12 continue with --chart-7 and --chart-8, then reuse the same eight at 1.5px with a 6 3 dash pattern. The chip identifies the dash pattern.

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
| Grid / axis rule / tick labels | --chart-grid / --border / --chart-axis (both Overlay axes use --chart-axis — an axis is never colored, because color is the run) |
| Series | --chart-1…8 by cohort slot; Overlay second metric = same color, dashed 3 2.5 |
| Event band + label | --event 6% fill, 1px --event leading edge, label 12px sans rotated 90° |
| Linked cursor + t chip | --primary line and chip, --primary-foreground text, one dot per run ringed --card |
| Hover card | --popover/--popover-foreground, --border, shadow --foreground 12%, --radius-md |
| Quality glyphs | ✓ --quality-good · ! --quality-suspect · ✕ --quality-bad (mono 700, glyph + label, never color alone) |
| Summary table | card --card/--border; header 12px --muted-foreground; sticky first column --card + 1px --border right edge; row hover --accent; numbers tabular right-aligned |
| Sheet (Add runs, Cohort) | --card on --border, scrim flat navy rgba(15,23,32,.35), shadow --foreground 18% |
| Cap line | --warning on --warning-bg, border --warning 40% — a limit, not an error, and never orange |
| Failed-run banner | --error on --error-bg, border --error 40%; Retry run = secondary button |
| Skeleton blocks | --muted, r 4 (plot block --muted 62%) — static, no pulse |
| Empty state | --card, dashed --border, icon + sentence --muted-foreground, action --primary |
| Focus (all interactive) | 2px --ring outline, offset 2 (fields: 2px --ring 25% ring shadow) |
| Motion | 120ms ease on background / border / color only |

Use orange only for event bands and their labels. Keep orange out of the header. Compare has no campaign action, so it leaves the reserved --cta unused.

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

## Behavior the screens assert

- The cohort shows 6 runs across two sites. Each run keeps its slot color in its chip, every panel, the hover card and the table. Removing a run frees its slot.

  The cap is 12. The strip (`“6 of 12 runs · colour is the run”`) and the sheet state the cap. At 12 of 12, the result list stays active. If the user adds a run at the cap, Compare asks which run to drop.

- The default view uses the Growth preset (viable cell density, viability, titer, IVCD), Grid, Align to inoculation and strict units. The “Show all 23 metrics” option stays opt-in, as on Run detail.

- Every panel uses the same x-axis domain in elapsed hours from inoculation. The domain runs from 0–336 h (the cohort’s longest run). Each run’s line stops at its own duration. The “Clock time” option changes only the labels on that axis. The “Align to induction” option sets each run’s zero to its own induction. It reduces the induction band to one line at t = 0.

- Each metric uses one y-axis domain across the cohort for run-to-run comparison. Take the union of the plotted runs and round the domain to the tick step.

- The linked cursor uses one t for all panels. Each x-axis shows a mono t chip. One hover card on the panel under the pointer lists every run at that t with its unit and quality glyph.

- Strict units plots only runs whose stored unit matches the panel. It names the excluded run in that panel’s footnote and in its table cell (“cells/mL”, never a bare dash). Warn converts units where a conversion exists and marks the converted series. Neither mode changes stored values.

- Use only a footnote for downsampling (“showing 800 of 5,214 points per run · extrema preserved”). Assay panels say “offline, no downsampling”.

- Overlay uses one chart, one axis group and at most two y-axes. Color identifies the run. Line style distinguishes metrics. The footnote names the metrics that stay in Grid view.

- During loading, the skeleton matches the grid’s columns, gaps and panel heights. Keep it static without a pulse.

- When one run fails, a banner above the grid names the run and counts the runs that rendered (`“5 of 6 runs are plotted”`). The banner offers Retry run. The failed run’s chip has a dashed border and an error glyph. Its table cells read “not loaded”. Every other run keeps rendering.

- The empty state shows “Pick 2–12 runs to compare”, one sentence and one action. Recent cohorts follow and restore runs, metrics and alignment together.

- At 375, the cohort strip becomes a Sheet. Its trigger still shows the six slot colors. Add stays visible in the header without a fixed overlay. Panels stack one per row and keep the 150px plot height. Chip and preset rows scroll inside their own containers. The summary table scrolls in its own container and keeps the run column pinned.

  The page never scrolls horizontally at any width.

- Show a glyph and label for every status and quality. Each panel exposes a text summary and “View as table”. Use ← → to step the cursor through t and ⇧ to jump to the next event band. Every control has a 2px --ring focus indicator. At 200% zoom, the grid uses one panel column. Only color animates, which meets the reduced motion requirement.

## A cohort strip, not a right rail

The July reference kept runs in a fixed 300px right rail. The rail uses space the whole time. At 1440 it removes a panel column, and at 1024 it leaves no room for the grid. Users build a cohort in bursts and then read the charts for minutes.

The strip makes the run list the legend in one 26px row of chips. That row has to be visible for readers to interpret the colors. The Sheet holds the controls for adding runs, including search, filters, statuses and the cap. It opens over the grid and closes again. Removing a run still takes one click in the run list, as in the rail.

The panel grid keeps the full 1152 content width at 1440. It keeps two columns at 1024. A cohort of six is legible at both widths. The strip states 6 of 12, and the sheet explains what happens at the cap. The primary action is “Add runs” in the header, the strip, the empty state and at 375.
