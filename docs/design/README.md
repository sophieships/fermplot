# Design language and surface specs

Read this before changing any user-facing surface. The redesign it describes shipped in
August 2026 (issues #563–#570).

## The design language

The direction is called "Hybrid Instrument" (Direction C). The implementation source of
truth is `frontend/src/app/globals.css`. The delivered design reference is
`claude-design-pack/tokens/hybrid-instrument-theme.css`; its colour, status, chart and radius
values match the live file, while its font aliases remain literal stacks so the export works
standalone. `claude-design-pack/tokens/globals.css` is the pre-redesign shadcn scaffold that
was attached to Claude Design as "the names to keep"; do not copy values from it.

Palette (light / dark):

| Token | Light | Dark | Use |
|---|---|---|---|
| `--background` | `#f2f6f7` | `#0f1720` | page ground |
| `--card` | `#ffffff` | `#16212c` | cards, popovers |
| `--foreground` | `#283749` | `#dce5ea` | text |
| `--muted-foreground` | `#57646f` | `#8fa0ad` | secondary text |
| `--border` / `--input` | `#dbe3e7` | `#24313d` | 1px structure |
| `--primary` / `--ring` | `#1d6b62` | `#4fb3a0` | teal: every piece of interactive chrome |
| `--event` | `#db7028` | `#dd7733` | orange: run-event and phase markers |
| `--cta` | `#b45114` | `#e08a48` | orange: at most one primary call to action per screen |
| `--warning` | `#8a6210` | `#dfc06a` | amber, never orange |
| `--success` | `#1e7a43` | `#6fce93` | |
| `--error` / `--destructive` | `#c03434` | `#f08c8c` | |
| `--info` | `#1d5fa8` | `#7cb5f0` | |

Rules the values encode: teal is all interactive chrome; orange is reserved for run events,
phase markers and one CTA per screen and is never a warning; neutrals are navy-biased;
accent colours never appear as chart series; borders carry structure, shadows are minimal;
`--radius` is 0.5rem.

The `--brand` rule: `--brand: var(--primary)` in both themes. The product mark
(`frontend/src/components/brand/fermplot-mark.tsx`) draws its accent with `var(--brand)`, so
changing the brand colour means changing that one token, never editing the SVG.

Typography: Geist for UI (400/500) and display (600); JetBrains Mono for IDs, hashes, units and
numeric entry. Four sizes: 12 (caption), 13 (mono only), 14 (body), 30 (page title, weight
600). Tabular numerals on every numeric column. Units live in panel titles and table headers,
never per cell. Fonts are loaded in `frontend/src/app/layout.tsx` with `next/font/google`, and
their variables go on `<html>`, not `<body>`, because Tailwind's preflight reads
`--font-sans` on `html`.

Token families in `globals.css`, each defined for `:root` and `.dark` and exposed to Tailwind
through `@theme inline`:

- shadcn base names (`--background`, `--card`, `--primary`, `--muted`, `--sidebar-*`, …).
- `--event`, `--cta`, `--cta-foreground`.
- Status, each with a `-bg` tint: `--success`, `--warning`, `--error`, `--info`, plus
  `--status-running`, `--status-aborted` (brick, distinct from event orange) and
  `--status-neutral` (draft with a dashed border, archived with a solid one).
- Quality, each with a `-bg` tint: `--quality-good`, `--quality-suspect`, `--quality-bad`.
  Quality is always glyph + label (✓ ! ✕), never colour alone.
- Charts: `--chart-1` … `--chart-8`, `--chart-axis`, `--chart-grid`. Light slots are
  `#2a78d6 #3a8f00 #d6409f #b8860b #7c4dff #8a6a00 #00879e #e34948`; dark slots are
  `#3a84dc #44a828 #d0529f #b98c0c #8b73ec #9c7d16 #189bb6 #dd5252`. Slots are assigned by
  plot order within one chart (first series = `--chart-1`), never by a global run identity,
  because no eight-colour set passes an all-pairs colour-vision test. A legend or direct
  labels are mandatory on every chart. If you change a slot, re-run the validator command
  quoted in the `globals.css` comment.

Which status and quality token each run state uses is decided once, in
`frontend/src/lib/status.ts` (`RUN_STATUS_META`, `QUALITY_META`).

## Surfaces with exports

Claude Design produced the specs the frontend was built from. They live under
`claude-design-pack/exports/`:

| Directory | Surface | Route |
|---|---|---|
| `design-system/` | foundations plus the components Run detail established | — |
| `run-detail/` | Run detail | `/runs/[id]` |
| `compare/` | Compare workspace | `/analytics/compare` |
| `runs-list/` | Runs library | `/runs` |

Each surface directory holds the canvas HTML export (canonical), the `.jsx` and `.css` it
renders from, `png/` renders at 1440 light, 1440 dark, 1024 and 375 plus each requested
state, and `spec.md`, a text conversion of the spec artboard. `design-system/` holds
`readme.md` (the rules of the system), `tokens/*.css`, and one directory per component with
its `.jsx`, `.d.ts`, `.prompt.md` and preview card. The `_ds/` directory inside each surface
export is the design system as it was when that surface was generated (`run-detail/_ds/` is
the earlier foundations-only version).

Reading a `spec.md`: every value is a token or a token multiple, in CSS px at 1×. The
sections are Type (the four sizes and where each applies), Spacing (a 4px grid, listed slot
by slot), geometry (panel or row dimensions per breakpoint), Tokens by element (the token
each part uses, which is what you copy), Parts (the shadcn/Radix/TanStack/ECharts part to
build each element from) and Behaviour (what the screens assert: states, cursor, footnote
versus banner rules). Where a spec deviates from the issue that requested it, the spec wins.

Other surfaces (dashboard, data library, upload, auth) have no export; they reuse the
design-system components.

## Changing a surface

1. Read the surface's `spec.md` and, for a component, its `.prompt.md` under
   `exports/design-system/components/`.
2. Take every colour from a token in `frontend/src/app/globals.css`. Add a named semantic
   token in the same PR if none fits; never write a hex literal in `frontend/src`.
3. Compose from existing components (`frontend/src/components`, `frontend/src/components/ui`)
   and extend `cva` variants rather than overriding class names.
4. Check light and dark at 1440, 1024 and 375; no horizontal page scroll.

`claude-design-pack/brand/` holds the mark SVGs: `fermplot-mark-c*.svg` are the Direction C
recolour; `fermplot-mark*.svg` carry the older purple accent.
