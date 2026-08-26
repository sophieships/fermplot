# fermPlot Design System — Direction C “Hybrid Instrument”

**fermPlot** — “bioprocess data, plotted.” A web app where bioprocess scientists and technicians upload bioreactor/AMBR CSV exports and get time-series plots, run-to-run comparison, curated measurements with quality flags, and exportable bundles. Users read dozens of runs a day on large monitors; they trust numbers, units and provenance and distrust anything that looks like a marketing dashboard. The wordmark is always **fermPlot** (lowercase f, capital P).

**Scope: foundations + the accepted Run detail parts.** Atomic parts (Button, Badge, Input, Select, Checkbox, Tabs, Tooltip, Dialog/Sheet, table cells) plus the components the accepted Run detail — Direction C design established: ChartFrame, MetricPanel, HoverCard, MetricChip, ChipBar, Segmented, PageHeader, EmptyState, Skeleton. Full page layouts, sidebar/top-bar chrome, KPI tiles and example screens remain absent; do not invent them from this system. Every dimension in the new components is verbatim from the Run detail build spec (`uploads/spec.md`); no token values changed.

## Sources
- `uploads/hybrid-instrument-theme.css` — the single source of truth for every token (validated copy, 2026-08-25). Every shadcn token name kept; every value taken verbatim; nothing added.
- `uploads/fermplot-mark-c.svg` / `uploads/fermplot-mark-c-dark.svg` — the product mark (light/dark), copied to `assets/logo.svg` and `assets/logo-dark.svg`. The mark’s accent reads `--brand`, which equals `--primary`.

## Colour policy (non-negotiable)
- `--primary` teal is EVERY piece of interactive chrome: buttons, links, focus rings, active tabs, selection.
- `--event` / `--cta` orange is reserved for run-event markers, phase markers, and at most ONE primary CTA per screen. Orange is never a warning; warning is `--warning` amber. Aborted uses `--status-aborted` brick — distinct from event orange.
- Neutrals are navy-biased; never chroma-zero grey.
- Chart palette (8 slots + axis/grid) is validated and final. Slots are assigned by plot order within one chart, never by entity identity; direct labels or a legend are always present (chart-4 is 3.2:1 on white). Accent colours never appear as chart series.
- Both themes ship; default is system (`prefers-color-scheme`), with `.light`/`.dark` class overrides.

## Content fundamentals
- Tone: literal, technical, unhurried. Copy states facts with units and timestamps; no exclamation, no persuasion, no emoji.
- Sentence case everywhere — titles, buttons, tabs, headers. Never ALL-CAPS tracking.
- Numbers always carry units; units render in JetBrains Mono and, in tables, live in the HEADER (`VCD (10⁶ cells/mL)`, `Titer (g/L)`, `DO (%)`; pH carries no unit), never repeated per cell.
- Mono is for hashes (`sha 9f3ac21`), lot numbers, units and numeric entry. Run names (`fp-mab-411_singapore_1000`) are Geist 500 — never mono.
- Runs are never deleted: they are archived, with a required reason, and can be restored. Confirmations name the object: “Archive run fp-mab-411_singapore_1000?” — never “Are you sure?”.
- State plainly what happens and what it affects: “It stays in Compare and exports until it is restored. Reason is required.”
- Quality is never colour alone: ✓ good, ! suspect, ✕ bad — glyph + label, always.

## Visual foundations
- **Color**: navy-biased neutrals; teal interactive chrome; reserved orange; amber warning; validated 8-slot chart palette. See the Colors cards.
- **Type**: Geist (UI 400/500, display 600) + JetBrains Mono (IDs/hashes/units). Scale: 12 / 13 (mono only, `--text-mono`) / 14 / 30 — every font size is a named token. Body 14px, captions 12px, hero numbers 30px/600 with mono units. Tabular numerals on every numeric column.
- **Backgrounds**: flat token surfaces only — no images, no illustrations, no textures, **no gradients**.
- **Borders carry structure**: cards and inputs are 1px-bordered (`--border`), not shadowed. Dashed border = draft/stale.
- **Shadows**: minimal, floating layers only — tooltip 0 1px 3px @ ~12%, dialog 0 8px 24px @ ~18%.
- **Radius**: base 0.5rem; sm 4 / md 6 (buttons, inputs) / lg 8 (cards, dialogs) / xl 12.
- **Hover**: background shifts via color-mix toward the foreground (~12–15%); ghost hovers fill with `--accent`. **Press**: a step further (~22%); no scaling, no bounce.
- **Motion**: 120ms ease color/border transitions only. No entrance animations, no spring physics.
- **Focus**: 2px `--ring` outline (or 2px 25% ring shadow on fields).
- **Transparency/blur**: none. Overlay scrims are flat navy rgba(15,23,32,.5) (dialog) / .35 (sheet).
- **Density**: instrument-dense — 28/32/36px controls, 6×10px table cell padding.

## Iconography
- Icons are Tabler, always inline SVG (the app uses @tabler/icons-react); never a webfont, never another set. Components embed the paths (24px grid, stroke-width 2, stroke currentColor, no fill) — currently check, chevron-down, x, settings.
- The only sanctioned non-Tabler glyphs are the quality characters ✓ ! ✕ (spec-defined), rendered in mono inside Badge.
- No emoji, ever.
- Brand assets: `assets/logo.svg` (light surfaces), `assets/logo-dark.svg` (dark surfaces). No other illustrations exist.

## Chart & run-page rules (established by the accepted Run detail design)
- **Panel title = metric name + unit, nothing else.** The unit (mono 12) lives in the panel title — and in tables, the header — never on the axis, never per cell or per point. pH and RQ carry no unit and show none.
- **Footnote vs banner**: a fact about one panel's own data is a footnote inside that panel ("showing 800 of 5,214 points · extrema preserved", "offline, no downsampling"); a condition spanning panels is a banner above the grid ("2 of 4 panels failed"). Failed panels keep their frame, state the cause, offer Retry — siblings keep rendering.
- **Series colour = plot order** (`--chart-1…8` by slot within one chart), never run identity. Direct labels or a legend are mandatory (chart-4 is 3.2:1 on white). Chip swatch = panel swatch = series colour.
- **Orange budget per screen**: event rules, event labels, phase bands (`--event` 4%, production only). The page header carries no orange; the reserved `--cta` stays unspent unless the screen genuinely has one campaign CTA.
- **One linked cursor, one hover card** for all panels at the shared t; the hover card's title is the shared t (mono 13/500) with clock time in mono 12 muted, and values carry their unit in muted 12.
- **Shared x-axis**: elapsed hours from inoculation, identical domain on every panel; clock time is a label swap, never a second axis. Overlay mode: one axis group, two y-axes maximum, footnote names what stayed behind.
- **Assay points are offline**: discrete markers (good filled r2.6 / suspect hollow r3.2), never downsampled, never joined.
- **Skeleton = the real grid**: same columns, gaps and panel heights, static, no pulse. Empty state = dashed card, icon + heading + one sentence + one action.
- Growth preset (viable cell density, viability, titer, IVCD) is the default view; "Show all metrics" is opt-in, never the default.

## Components
Button, Badge, Input, Select, Checkbox, Tabs, Tooltip, Dialog, Sheet, Th, Td, ChartFrame, MetricPanel, HoverCard, MetricChip, ChipBar, Segmented, PageHeader, EmptyState, Skeleton.

- `components/buttons/` — **Button** (primary / secondary / ghost / destructive / cta; sm 28 / md 32 / lg 36)
- `components/badges/` — **Badge** (status: draft, pending, running, completed, failed, aborted, archived · quality: good, suspect, bad · validation: info, warn, error, stale)
- `components/forms/` — **Input** (mono, invalid), **Select**, **Checkbox**
- `components/navigation/` — **Tabs** (underline, mono counts)
- `components/feedback/` — **Tooltip** (bordered popover bubble, provenance facts)
- `components/overlays/` — **Dialog** (interrupts: blocking decisions, 440px) vs **Sheet** (accompanies: reference while working, 400px right panel)
- `components/table/` — **Th** (12px, unit in mono 12px), **Td** (dense 14px, numeric = tabular right-aligned, strong = run names in Geist 500, mono 13px for hashes/lots)
- `components/charts/` — **ChartFrame** (34 gutter / 150 plot / 18 axis band; grid, events, phase bands, linked cursor, direct labels), **MetricPanel** (card, unit-in-title, footnote, failure + retry), **HoverCard** (304w shared tooltip, mono values, quality glyphs)
- `components/controls/` — **MetricChip** (h26, swatch + label + mono unit + remove), **ChipBar** (chips + dashed Add metric), **Segmented** (h30/24 toggle group: presets, x-axis, layout)
- `components/header/` — **PageHeader** (30/600 run title · status Badge · fact row · Started/Ended/Duration mono · md actions)
- `components/states/` — **EmptyState** (dashed card, one sentence, one action), **Skeleton/SkeletonPanel** (static, panel-identical geometry)

### Intentional additions
- `Button variant="cta"` — the theme file reserves `--cta` for “the one CTA”; the variant makes that expressible (governed: max one per screen).
- Dialog + Sheet as components — the brief asked for “Sheet vs Dialog rules”; the components embody the rules (see `components/overlays/`).
- Th/Td cell components — carriers for the mandated table cell typography.

## Index
- `styles.css` — global entry (imports everything below)
- `tokens/colors.css` — all colour tokens (`:root` light, `.dark` dark)
- `tokens/theme-default.js` — optional one-liner that makes the default theme follow the OS (adds `.dark` from `prefers-color-scheme` unless `.light`/`.dark` is set explicitly)
- `tokens/typography.css` — Geist + JetBrains Mono (Google Fonts) and the type scale
- `tokens/radius.css`, `tokens/base.css` (element defaults, link colours)
- `assets/` — logo.svg, logo-dark.svg
- `guidelines/` — foundation specimen cards + `how-to-use.html` (one-page token & rules reference)
- `components/` — the primitives above (each with .d.ts, .prompt.md and a specimen card)

## Caveats
- Fonts load from Google Fonts CDN (Geist, JetBrains Mono — exact families, not substitutes); no font binaries in the repo. Provide licensed woff2 files to self-host.
- Default-is-system is delivered by `tokens/theme-default.js` (include once, defer ok) rather than duplicated CSS; pages that can't run JS should set `class="dark"` themselves.
