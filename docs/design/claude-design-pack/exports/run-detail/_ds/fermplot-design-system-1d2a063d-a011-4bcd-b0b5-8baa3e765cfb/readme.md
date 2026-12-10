# fermPlot Design System — Direction C “Hybrid Instrument”

**fermPlot** — “bioprocess data, plotted.”

Bioprocess scientists and technicians upload bioreactor/AMBR CSV exports to this web app. They get time-series plots, run-to-run comparison, curated observations with quality labels and exportable bundles. Users read dozens of runs a day on large monitors. They trust numbers, units and provenance. They distrust interfaces that look like marketing dashboards. Always write the wordmark as **fermPlot** (lowercase f, capital P).

**Scope: foundations only, by design.** The basic parts are Button, Badge, Input, Select, Checkbox, Tabs, Tooltip, Dialog/Sheet and table cell typography.

The system deliberately omits page layouts, sidebar, page header, chart frame, metric panels, KPI tiles, empty states and example screens. The surface projects are deciding these parts. The design system gains these parts after those decisions. Do not invent these parts from this system.

## Sources
- Use `uploads/hybrid-instrument-theme.css` as the sole reference for every token (validated copy, 2026-08-25). The copy keeps every shadcn token name and value verbatim and adds nothing.
- The light and dark product marks come from `uploads/fermplot-mark-c.svg` / `uploads/fermplot-mark-c-dark.svg`. The export keeps copies in `assets/logo.svg` and `assets/logo-dark.svg`. The mark’s accent reads `--brand`, which equals `--primary`.

## Color policy (non-negotiable)
- Use `--primary` teal for all interactive controls, including buttons, links, focus rings, active tabs and selection.
- Use `--event` / `--cta` orange only for run-event markers, phase markers and at most one primary call to action per screen. Use `--warning` amber for warnings. Aborted uses `--status-aborted` brick, distinct from event orange.
- Neutral colors have a navy tint. Never use zero-chroma gray.
- The chart palette has passed validation and is final. It covers 8 slots plus the axis and grid. Assign slots by plot order within each chart, without using entity identity. Always use direct labels or a legend (chart-4 is 3.2:1 on white). Keep accent colors out of chart series.
- The design system ships both themes. The default follows the system (`prefers-color-scheme`). The `.light`/`.dark` classes override that default.

## Content fundamentals
- Tone: literal, technical, unhurried. Copy states facts with units and timestamps; no exclamation, no persuasion, no emoji.
- Sentence case everywhere — titles, buttons, tabs, headers. Never ALL-CAPS tracking.
- Always show a unit with a number where the metric has a unit. Use JetBrains Mono for units. In tables, put units only in the header (`VCD (10⁶ cells/mL)`, `Titer (g/L)`, `DO (%)`). pH has no unit.
- Mono is for hashes (`sha 9f3ac21`), lot numbers, units and numeric entry. Run names (`fp-mab-411_singapore_1000`) are Geist 500 — never mono.
- fermPlot archives runs and requires a reason. It never deletes runs and can restore them. Name the object in confirmations. Use “Archive run fp-mab-411_singapore_1000?” and never “Are you sure?”.
- State plainly what happens and what it affects. Use copy such as `“It stays in Compare and exports until it is restored. Reason is required.”`.
- Always show a glyph and label for quality (✓ good, ! suspect, ✕ bad). Color alone is insufficient.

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

## Components
Button, Badge, Input, Select, Checkbox, Tabs, Tooltip, Dialog, Sheet, Th, Td.

- `components/buttons/` — **Button** (primary / secondary / ghost / destructive / cta; sm 28 / md 32 / lg 36)
- `components/badges/` — **Badge** (status: draft, pending, running, completed, failed, aborted, archived · quality: good, suspect, bad · validation: info, warn, error, stale)
- `components/forms/` — **Input** (mono, invalid), **Select**, **Checkbox**
- `components/navigation/` — **Tabs** (underline, mono counts)
- `components/feedback/` — **Tooltip** (bordered popover bubble, provenance facts)
- `components/overlays/` — **Dialog** (interrupts: blocking decisions, 440px) vs **Sheet** (accompanies: reference while working, 400px right panel)
- `components/table/` — **Th** (12px, unit in mono 12px), **Td** (dense 14px, numeric = tabular right-aligned, strong = run names in Geist 500, mono 13px for hashes/lots)

### Intentional additions
- `Button variant="cta"` — the theme file reserves `--cta` for “the one CTA”; the variant makes that expressible (governed: max one per screen).
- Dialog + Sheet as components — the brief asked for “Sheet vs Dialog rules”; the components embody the rules (see `components/overlays/`).
- Th/Td cell components — carriers for the mandated table cell typography.

## Index
- `styles.css` — global entry (imports everything below)
- `tokens/colors.css` contains all color tokens (`:root` light, `.dark` dark).
- The optional one-line script `tokens/theme-default.js` makes the default theme follow the OS. It adds `.dark` from `prefers-color-scheme` unless the page explicitly specifies `.light`/`.dark`.
- `tokens/typography.css` — Geist + JetBrains Mono (Google Fonts) and the type scale
- `tokens/radius.css`, `tokens/base.css` (element defaults and link colors)
- `assets/` — logo.svg, logo-dark.svg
- `guidelines/` — foundation specimen cards + `how-to-use.html` (one-page token & rules reference)
- `components/` — the primitives above (each with .d.ts, .prompt.md and a specimen card)

## Caveats
- Fonts load from Google Fonts CDN (Geist, JetBrains Mono — exact families, not substitutes); no font binaries in the repo. Provide licensed woff2 files to self-host.
- `tokens/theme-default.js` supplies the system default without duplicating CSS. Include the script once. Deferring it is optional. Pages that can't run JS should set `class="dark"` themselves.
