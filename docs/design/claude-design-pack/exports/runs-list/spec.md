<!-- Extracted from the 'Runs library — build spec' artboard inside 'Runs library.dc.html' (Claude Design export, project C v2, 2026-08-25). The canvas artboard is canonical; this file exists so the spec can be attached as text. -->

## Runs library — Direction C · build spec

Every value is a token or a token multiple. Sizes use CSS px at 1×. The app uses the Next 15 app router, React 19, Tailwind v4 with shadcn token names and Radix primitives. It uses TanStack Table on a semantic <table> and Tabler icons.

The page header, sidebar, top bar, chips, type and spacing keep the accepted Run detail values. The sections below describe what the library adds.

### Type — the same four sizes

| Role | Token | Size / weight | Family | Applied to |
|---|---|---|---|---|
| Page title | --text-hero | 30 / 600, -0.015em | Geist | “Runs” |
| UI body | --text-body | 14 / 400 | Geist | Nav, menu and picker rows, metric values, empty-state sentence |
| UI emphasis | --text-body | 14 / 500 | Geist | Run names, buttons, active nav, group names, selection count |
| Caption | --text-caption | 12 / 400–500 | Geist | Fact row, filter chips, column headers, second line, quality summary, footnotes |
| Mono run | --text-mono | 13 / 400, tabular | JetBrains Mono | Start dates, durations, page numbers, counts inside sentences |
| Mono caption | --text-caption | 12 / 400, tabular | JetBrains Mono | Units in column headers and picker rows, group counts |

Put units in column headers, never in a cell. Put the aggregate name beside the unit, as in Titer g/L last and VCD 10⁶ cells/mL max. Show metric values in right-aligned Geist 14 with tabular numerals. Show dates and durations in mono 13. Use Geist 500 for run names. Use sentence case everywhere.

### Spacing — 4px base grid

| Slot | px |
|---|---|
| Page padding (≥1024) | 20 top / 24 sides / 24 bottom |
| Page padding (375) | 20 / 16 / 24 |
| Title → fact row | 7 |
| Fact row → filter bar | 16 |
| Filter bar → control row | 12 |
| Control row → table | 16 |
| Filter chip gap / control gap | 6 / 8 |
| Table cell padding | 0 10 (6 10 in the header) |

### Density and row geometry

| Part | px |
|---|---|
| Row — comfortable (default) | 38, two lines |
| Row — compact | 28, name only |
| Header row (two lines on metric columns) / group row / footer | 46 / 30 / 44 |
| Status and quality chips | h 20 · pad 0 8 · r 4 |
| Sparkline | 40 × 16 · stroke 1.5 |
| Row action buttons | h 22 · pad 0 6 · r 4 |
| Selection bar | h 46 · 22 from the bottom · r 8 |

### Columns — 10 at 1440, the same 10 at 1024 with the container scrolling, 7 at 375

| Column | Width | Alignment | Content |
|---|---|---|---|
| Select | 36, pinned | — | DS Checkbox; the header box is indeterminate while a page is partly selected |
| Run | 204, pinned | left | Name Geist 500; program · site as a muted 12 second line, comfortable only |
| Status | 92 | left | DS Badge — draft, pending, running, completed, failed, aborted, archived |
| Quality | 172 | left | Glyph + count: ! 2 suspect · ✕ 0 bad; clean runs read ✓ Clean; a run with no measurements says why |
| VCD trend | 80 | left | Sparkline of the headline metric in --chart-1; dropped first when the container narrows |
| Started | 112 | left | Human date, mono 13; ISO 8601 with zone in the title attribute |
| Duration | 88 | left | Mono 13; running runs show elapsed |
| Titer g/L · last | 96 | right | Added metric column, 2 dp, tabular |
| VCD 10⁶ cells/mL · max | 164 | right | Added metric column, 1 dp, tabular |
| Row actions | 100 | right | Open · Compare, revealed on hover and on keyboard focus |

The table has a minimum width of 1144. At 1440 the content column is 1152 and nothing scrolls. At 1024 the content column is 920. The table scrolls inside .fp-tbl__scroll with select and Run pinned. At 375 the table has seven columns and a minimum width of 808, and scrolls the same way. The page itself never scrolls horizontally.

### Tokens by element

| Element | Tokens |
|---|---|
| Page canvas / sidebar / top bar | --background · --sidebar + --sidebar-border · --card with --border bottom |
| Table card, sticky header | --card, 1px --border, --radius-lg (8); the header keeps --card so rows pass under it |
| Row hover / selected row | --accent at 55% over --card / --accent; pinned cells carry the same background so they cover scrolled cells |
| Group row | --muted, name --foreground 14/500, count mono 12 --muted-foreground |
| Status chips | DS Badge: --success, --status-running, --error, --status-aborted, --warning, --status-neutral (draft dashed) |
| Quality glyphs | ✓ --quality-good · ! --quality-suspect · ✕ --quality-bad, mono 700 — glyph and label, never color alone |
| Sparkline | --chart-1: one series, so slot 1 — the color never encodes run identity; the two metric columns are its text alternative |
| Filter chip | --card on --border; attribute and operator --muted-foreground, value --foreground 500; remove × ghost → --accent |
| “+ Filter” and “Add column” | dashed --border → --primary on hover, label --primary, hover bg --accent (dashed = add, as on Run detail) |
| Sort affordance | Unsorted arrows at 50% --muted-foreground; the sorted header is --foreground with a solid arrow and aria-sort |
| Upload | --cta / --cta-foreground — the one orange on the screen; no other element on this page is orange |
| Selection bar | --popover on --border, shadow --foreground 18%, Compare --primary, Archive ghost |
| Skeleton / empty / onboarding step | --muted r 4, static · --card dashed --border · step card --background on --border, index mono in --secondary |
| Focus / motion | 2px --ring outline, offset 2 · 120ms ease on background, border and color only |

### Parts — what an engineer builds each thing from

| Screen element | Part |
|---|---|
| Sidebar, icon rail, 375 navigation | shadcn Sidebar (Radix Collapsible for Analytics; Radix Dialog-based Sheet at 375) |
| Breadcrumb, ⌘K search | shadcn Breadcrumb · shadcn Command (cmdk) in Radix Dialog |
| The table | TanStack Table on a semantic <table> with DS Th/Td — getGroupedRowModel for experiments, column pinning for select + Run, sticky thead, row virtualization above 200 rows |
| Sort | TanStack sorting; each header is a button inside <th>, with aria-sort and a Tabler arrow |
| Select, select-all | TanStack rowSelection + DS Checkbox (Radix Checkbox); shift-click extends a range |
| Filter chip (attribute · operator · value) | Radix Popover + shadcn Command, three steps in one popover; the chip is a DS chip, “Clear all” a ghost DS Button |
| Group by | Radix DropdownMenu (Experiment · Program · Site · None) |
| Density | Radix ToggleGroup (single) as DS Segmented, persisted per user |
| Add column | Radix Popover.Content + shadcn Command (CommandInput, CommandGroup per family, CommandItem) + DS Checkbox; type icon left, unit mono right |
| Row actions | DS Button ghost sm; hidden with opacity, revealed by :hover and :focus-within — never hover-only |
| Selection bar | Radix Toolbar, non-modal, pinned to the content area (not a fixed page overlay) |
| Archive (bulk) | Radix AlertDialog 440 wide, reason required, names the count: “Archive 4 runs?” |
| Status, quality | DS Badge (status and quality variants) |
| Loading, no matches, no runs | DS Skeleton (static) · in-table message + DS Button · DS EmptyState (dashed card) |
| Pagination | Two DS Buttons, secondary sm; page state in the URL |
| Icons | @tabler/icons-react, inline SVG, stroke 1.75–2 |

### Behavior the screens assert

- The library shows 1,010 runs at 50 per page. The server filters and sorts the runs. Grouping by experiment arranges the runs on the current page into groups. The group count gives the size of the experiment (for example, “8 runs”).

- Show the sort state with an arrow and aria-sort. Sort one column at a time. By default, sort Started in descending order.

- Selection survives paging and filtering. Compare takes at most 12 runs. The selection bar shows how many of the 12 slots the selection uses. It disables Compare when the selection exceeds 12. Export CSV exports the selection. The toolbar’s Export CSV exports the filter.

- Archiving is reversible. The archive dialog asks for a reason and names what the action affects. fermPlot never deletes runs. Show Archive only to admins.

- Show quality with a glyph and count. For a run without observations, show “Not ingested” or “23 mappings to review” in place of the unavailable count.

- Show an em dash for a missing number and give the reason in the title. Never use a bare “--” or invent a unit.

- Row hover and keyboard focus both reveal Open · Compare. The whole row serves as a link target. The actions are buttons inside it.

- The loading skeleton uses the same grid and row heights. It stays static without a pulse, so nothing reflows when data arrives. A failed page keeps the last good rows and shows a banner with Retry above them.

- At 375 the page keeps the table. The sidebar becomes a Sheet. Upload stays in the flow above the list. Select and Run stay pinned. The other columns scroll inside the table container.
