<!-- Converted from 'Run detail - spec.html' (Claude Design export, project A, revised 2026-08-25). The HTML is canonical; this file exists so the spec can be attached as text to the design system and to projects B/C. -->

# Run detail — Direction C · build spec

Every value is a token or a token multiple. Sizes use CSS px at 1×. The app uses Next 15, React 19, Tailwind v4 with shadcn token names and Radix primitives. It uses ECharts, TanStack Table and Tabler icons. The screens show Run detail — Direction C.

## Type — the scale has four sizes; nothing on this screen invents a fifth

| Role | Token | Size / weight | Family | Applied to |
|---|---|---|---|---|
| Page title | --text-hero | 30 / 600, -0.015em | Geist | Run name fp-mab-411_singapore_1000 — never mono |
| UI body | --text-body | 14 / 400 | Geist | Nav items, tabs, menu items, picker rows, empty-state sentence |
| UI emphasis | --text-body | 14 / 500 | Geist | Panel titles, active tab, buttons, active nav, dialog/menu headings |
| Caption | --text-caption | 12 / 400–500 | Geist | Fact row, meta labels, chips, presets, panel footnote, event labels, group headers |
| Mono run | --text-mono | 13 / 400, tabular | JetBrains Mono | Timestamps, durations, hover-card values, tab counts, program & organism codes |
| Mono caption | --text-caption | 12 / 400, tabular | JetBrains Mono | Units in panel titles and chips, axis tick labels, counts inside sentences |

Show units in panel titles and table headers. Omit units from individual cells. pH and RQ have no units. Show none for either metric. Use sentence case everywhere. Do not use all-caps tracking.

## Spacing — 4px base grid

| Slot | px |
|---|---|
| Page padding (≥1024) | 20 top / 24 sides / 24 bottom |
| Page padding (375) | 20 / 16 / 24 |
| Title → fact row | 7 |
| Fact row → Started/Ended/Duration | 13 |
| Header → tabs | 16 |
| Tabs → chip bar | 16 |

| Slot | px |
|---|---|
| Chip bar → control row | 12 |
| Control row → panel grid | 16 |
| Panel grid gap (row and column) | 16 |
| Grid → axis footnote | 12 |
| Fact-row separator gap | 8 |
| Meta column gap | 26 |

## Panel geometry — 3 columns at 1440 · 2 at 1024 · 1 at 375

| Width | Chrome | Content | Cols | Panel | Plot | Panel height |
|---|---|---|---|---|---|---|
| 1440 | Sidebar 240 | 1152 | 3 | 373 | 313 × 150 | 245 |
| 1024 | Icon rail 56 | 920 | 2 | 452 | 392 × 150 | 245 |
| 375 | Off-canvas sheet | 343 | 1 | 343 | 283 × 150 | 245 |

| Panel part | px |
|---|---|
| Card padding | 10 / 12 |
| Header row height | 24 |
| Swatch (title + chip + hover card) | 12 × 3, r 2 |
| Y-axis gutter | 34 |
| Plot height / x-axis band | 150 / 18 |
| Series stroke / grid / axis line | 1.5 / 1 / 1 |
| Assay marker (good / suspect) | r 2.6 filled / r 3.2 hollow |
| Cursor line / dot / t-chip | 1 / r 3 / 42 × 15 |
| Per-panel menu button | 24 × 24 |

| Control | px |
|---|---|
| Metric chip | h 26 · pad 0 4 0 8 · gap 6 · r 4 |
| Chip remove (×) | 18 × 18 · r 3 · icon 12 |
| Add metric (dashed) | h 26 · pad 0 8 · r 4 |
| Segmented (presets, x-axis, layout) | h 30 outer · 24 inner · pad 2 · r 6/4 |
| Buttons | sm 28 · md 32 (header) · lg 36 |
| Top bar / nav item / rail item | 44 / 30 / 32 |
| Metric picker | w 344 · list max-h 296 · row 28 |
| Hover card | w 304 · row 21 · pad 7 9 8 |
| Overflow menu / archive form | w 196 / 312 · item 30 |

Panel and skeleton heights match, so nothing reflows when data arrives. At 375 the run name breaks at the underscore and keeps its size on the type scale. The chip bar and tab list scroll inside their own containers. The page never scrolls horizontally.

## Tokens by element

| Element | Tokens |
|---|---|
| App background / page canvas | --background |
| Sidebar / rail | --sidebar, --sidebar-border, --sidebar-foreground; active item --sidebar-accent + --sidebar-accent-foreground |
| Top bar | --card bg, --border bottom; search field --input border on --background; ⌘K hint --muted-foreground |
| Run name / status chip | --foreground; Badge variant="completed" → --success on --success-bg, border --success 40% |
| Fact row, meta labels, footnotes | --muted-foreground; separators --muted-foreground 55% |
| Compare (primary) | --primary / --primary-foreground; hover mix 86% --foreground; press 78% |
| Export bundle (secondary) | --secondary / --secondary-foreground, border --border |
| Overflow trigger / icon buttons | ghost: transparent → --accent / --accent-foreground on hover |
| Archive confirm | Input --input/--ring; confirm button --primary / --primary-foreground — archiving is reversible, so it is not destructive |
| Tabs | rail --border; rest --muted-foreground; active --foreground + 2px --primary underline; counts mono --muted-foreground |
| Metric chip | --card on --border, label --foreground, unit --muted-foreground, swatch --chart-1…8 |
| Add metric (dashed = opt-in/add) | border dashed --border → --primary on hover; label --primary; hover bg --accent |
| Segmented controls | --card on --border; selected --accent / --accent-foreground |
| Checkbox “Show all 23 metrics” | --input border, checked --primary + --primary-foreground glyph |
| Panel card | --card, 1px --border, --radius-lg (8) |
| Grid lines / axis rule / tick labels | --chart-grid / --border / --chart-axis |
| Series (by plot order in that chart) | --chart-1 --chart-2 --chart-3 --chart-4 … 8 — never tied to run identity |
| Event rules + labels | --event (1px solid, label 12px sans, rotated 90°) |
| Phase band | production only, --event 4% — the batch phase 0–72 h stays --card |
| Linked cursor + t chip | --primary line and chip, --primary-foreground text, dot ringed --card |
| Hover card | --popover / --popover-foreground, --border, shadow --foreground 12%, --radius-md |
| Quality glyphs | ✓ --quality-good · ! --quality-suspect · ✕ --quality-bad (mono 700, glyph + label, never color alone) |
| Popovers, menus, picker | --popover, --border, shadow --foreground 18%, --radius-lg; item hover --accent |
| Skeleton blocks | --muted, r 4 (plot block --muted 62%) — static, no pulse |
| Empty state | --card, dashed --border, icon + sentence --muted-foreground, primary action --primary |
| Failure banner / failed panel | --error on --error-bg, border --error 40%; retry = secondary button |
| Focus (all interactive) | 2px --ring outline, offset 2 (fields: 2px --ring 25% ring shadow) |
| Motion | 120ms ease on background/border/color only |

Use orange only for event lines, event labels and phase bands. Keep orange out of the header. Compare is an interface control, so leave the one reserved --cta unused.

## Parts — what an engineer builds each thing from

| Screen element | Part |
|---|---|
| Sidebar, icon rail, 375 off-canvas nav | shadcn Sidebar (Radix Collapsible for Analytics; Radix Dialog-based Sheet at 375) |
| Breadcrumb, ⌘K search | shadcn Breadcrumb · shadcn Command (cmdk) in Radix Dialog |
| Status chip, quality chips | DS Badge (variants completed / good / suspect / bad) |
| Compare, Export bundle, Retry, Upload | DS Button (primary / secondary / ghost) |
| Overflow → Rename / Archive + inline reason | Radix DropdownMenu.Root/Trigger/Content/Item; the archive step swaps Content for a form (DS Input + primary Button) — no nested Dialog |
| Section tabs | Radix Tabs.Root/List/Trigger (DS Tabs, underline, mono counts) |
| Preset / x-axis / Panels–Overlay switches | Radix ToggleGroup (single) |
| “Show all 23 metrics” | DS Checkbox (Radix Checkbox) |
| Add metric picker | Radix Popover.Content + shadcn Command (CommandInput / CommandGroup per family / CommandItem) + DS Checkbox; DS Input for search |
| Panel | shadcn Card + ECharts grid (one instance per panel, shared axisPointer group for the linked cursor) |
| Per-panel menu (Export PNG, View as table) | Radix DropdownMenu; “View as table” opens a Sheet with TanStack Table on a semantic <table> (DS Th/Td) |
| Hover card | ECharts tooltip formatter rendering the DS hover-card markup (Radix HoverCard for the keyboard path) |
| Provenance on a point (sha, lot, mapping) | DS Tooltip; longer provenance in DS Sheet |
| Icons | @tabler/icons-react, inline SVG, stroke 1.75–2 |

## Behavior the screens assert

- The Growth preset is the default view. It shows 4 panels for viable cell density, viability, titer and IVCD. “Show all 23 metrics” is opt-in.
- Every panel shares the same x-axis domain, 0–312 h from inoculation. Clock time changes only the labels on that axis.
- The linked cursor uses one t for all panels (186.0 h in the example). Each x-axis has a mono t chip. The four panels share one hover card.
- Each online panel discloses downsampling with “showing 800 of 5,214 points · extrema preserved”. Assay panels say “offline, no downsampling”.
- Overlay uses one axis group and at most two y-axes. The footnote names the metrics that stay in Panels view.
- During loading, the skeleton reuses the exact panel grid. It stays motionless.
- A failed panel keeps its frame, states the cause and offers Retry panel. A banner at the top counts the failures. Working panels keep rendering.
- The archive menu names the run and requires a reason inline. fermPlot never deletes the run.

## Tabs, not a right inspector

The chart frame is central to the product. At 1440, a 320–400px inspector takes a column from the grid and reduces it from three panels to two. At 1024 the inspector leaves no room for the grid. Users read the run’s secondary information (assays, quality, mappings, events) in bursts. They do not keep it open while plotting.

Use the tabs Overview · Data · Analysis · Assays · Quality · Mappings · Events. Show counts in mono on the tab bar. Users see 26 assays, 3 quality marks, 23 mappings and 4 events without opening the tabs.

Use a right Sheet over the grid when a user needs provenance for one object while working. The Sheet serves “View as table” for one panel and assay result details (value, unit, quality, lot, mapping, file sha). At 375, use the same Sheet pattern for navigation.

## Observation time in the hover card

Addendum dated 2026-09-04.

The hover card stays 304px wide, with 21px rows and 7px / 9px / 8px padding. Each reading stays on one row at the existing caption and mono sizes. Do not add a second line or use 10px type.

When a reading's observation time differs from the cursor, show the observation time after the unit in the value suffix (4.20 g/L @ 48.0 h). Keep the unit.

For a reading outside its series tolerance, keep the nearest observation time beside "no nearby observation". Leave the numeric value and quality glyph blank. The metric name takes at least 40% of the row. Truncate the message before the name.
