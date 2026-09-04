<!-- Converted from 'Run detail - spec.html' (Claude Design export, project A, revised 2026-08-25). The HTML is canonical; this file exists so the spec can be attached as text to the design system and to projects B/C. -->

# Run detail — Direction C · build spec
Every value below is a token or a token multiple. Sizes are CSS px at 1× (Next 15 / React 19 / Tailwind v4 with shadcn token names, Radix primitives, ECharts, TanStack Table, Tabler icons). Screens: Run detail — Direction C.
## Type — the scale has four sizes; nothing on this screen invents a fifth

| Role | Token | Size / weight | Family | Applied to |
|---|---|---|---|---|
| Page title | --text-hero | 30 / 600, -0.015em | Geist | Run name fp-mab-411_singapore_1000 — never mono |
| UI body | --text-body | 14 / 400 | Geist | Nav items, tabs, menu items, picker rows, empty-state sentence |
| UI emphasis | --text-body | 14 / 500 | Geist | Panel titles, active tab, buttons, active nav, dialog/menu headings |
| Caption | --text-caption | 12 / 400–500 | Geist | Fact row, meta labels, chips, presets, panel footnote, event labels, group headers |
| Mono run | --text-mono | 13 / 400, tabular | JetBrains Mono | Timestamps, durations, hover-card values, tab counts, program & organism codes |
| Mono caption | --text-caption | 12 / 400, tabular | JetBrains Mono | Units in panel titles and chips, axis tick labels, counts inside sentences |

Units live in the panel title (and, in tables, the header) — never repeated per cell. pH and RQ carry no unit and show none. Sentence case everywhere; no ALL-CAPS tracking.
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

Panel and skeleton heights are identical, so nothing reflows when data arrives. At 375 the run name breaks at the underscore rather than shrinking below the type scale; the chip bar and the tab list scroll inside their own containers — the page never scrolls horizontally.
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
| Quality glyphs | ✓ --quality-good · ! --quality-suspect · ✕ --quality-bad (mono 700, glyph + label, never colour alone) |
| Popovers, menus, picker | --popover, --border, shadow --foreground 18%, --radius-lg; item hover --accent |
| Skeleton blocks | --muted, r 4 (plot block --muted 62%) — static, no pulse |
| Empty state | --card, dashed --border, icon + sentence --muted-foreground, primary action --primary |
| Failure banner / failed panel | --error on --error-bg, border --error 40%; retry = secondary button |
| Focus (all interactive) | 2px --ring outline, offset 2 (fields: 2px --ring 25% ring shadow) |
| Motion | 120ms ease on background/border/colour only |

Orange budget on this screen: event rules, event labels, phase bands. Nothing else — the header has no orange, and the one reserved --cta is deliberately unspent, since Compare is chrome, not a campaign.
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

## Behaviour the screens assert
- Default view — Growth preset, 4 panels: viable cell density, viability, titer, IVCD. “Show all 23 metrics” is opt-in and never the default.
- Shared x — elapsed hours from inoculation, 0–312 h, identical domain on every panel; Clock time is a label swap, not a second axis.
- Linked cursor — one t for all panels (186.0 h shown), with a mono t chip on each x-axis and one hover card, not four.
- Downsampling is disclosed — “showing 800 of 5,214 points · extrema preserved” per online panel; assay panels say “offline, no downsampling”.
- Overlay — one axis group, two y-axes maximum, and the footnote names the metrics that stay behind in Panels view.
- Loading — skeleton reuses the exact panel grid; no motion.
- Partial failure — failed panel keeps its frame, states the cause, offers Retry panel; a banner at the top counts the failures. Working panels keep rendering.
- Archive — reason required, asked inline in the menu, naming the run; the run is never deleted.
## Tabs, not a right inspector
Tabs win here. The signature of this product is the chart frame, and a 320–400px inspector costs the panel grid a whole column at 1440 (three panels become two) and all of it at 1024 — the run’s secondary information (assays, quality, mappings, events) is read in bursts, not held open while plotting. So: Overview · Data · Analysis · Assays · Quality · Mappings · Events as tabs, with counts in mono so the tab bar itself reports 26 assays, 3 quality flags, 23 mappings, 4 events without being opened. The inspector idea is kept for the one case it is genuinely better — a single object needs provenance while you keep working — where a right Sheet opens over the grid: “View as table” for one panel, and the assay-point detail (value, unit, quality, lot, mapping, file sha). At 375 the same Sheet is the pattern for navigation.

## Hover-card observation time addendum (2026-09-04)
The hover card stays 304px wide, with 21px rows and 7px / 9px / 8px padding. Each reading stays on one row at the existing caption and mono sizes: no secondary line, no 10px type. When a reading's observation time differs from the cursor, the observation time follows the unit in the value suffix (4.20 g/L @ 48.0 h); the unit is never dropped. A reading outside its series tolerance keeps the nearest observation time beside "no nearby observation", while its numeric value and quality glyph stay blank; the metric name holds at least 40% of the row and the message truncates before the name does.
