# Design language and surface specs

Read this before changing any user-facing surface. The redesign it describes shipped in
August 2026.

## The design language

Direction C is "Hybrid Instrument". Use `frontend/src/globals.css` as the
authoritative implementation file. The delivered design reference is
`claude-design-pack/tokens/hybrid-instrument-theme.css`. Its color, status, chart and radius
values match the live file. Its font aliases still use literal stacks so the export works
standalone.

The design team attached the pre-redesign shadcn scaffold, `claude-design-pack/tokens/globals.css`,
to Claude Design as "the names to keep". Do not copy values from it.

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

Use teal for all interactive controls. Use orange only for run events, phase markers and
one primary call to action per screen. Never use orange for a warning. Neutral colors
have a navy tint. Keep accent colors out of chart series. Use borders for structure and
keep shadows minimal.

`--radius` is 0.5rem.

The `--brand` rule: `--brand: var(--primary)` in both themes. The product mark
(`frontend/src/components/brand/fermplot-mark.tsx`) draws its accent with `var(--brand)`, so
change the brand color through that token alone. Do not edit the SVG for a color change.

Use Geist for UI text (400/500) and display text (600). Use JetBrains Mono for IDs, hashes,
units and numeric entry. The four sizes are 12 for captions, 13 for mono only, 14 for body
text and 30 for page titles at weight 600. Use tabular numerals in every numeric column.
Show units only in panel titles and table headers. The Fontsource packages load both fonts.

`--font-sans` and `--font-mono` in `globals.css` name the fonts.

`globals.css` defines each token family for `:root` and `.dark`. It exposes the families to
Tailwind through `@theme inline`.

- shadcn base names (`--background`, `--card`, `--primary`, `--muted`, `--sidebar-*`, …).
- `--event`, `--cta`, `--cta-foreground`.
- Status, each with a `-bg` tint: `--success`, `--warning`, `--error`, `--info`, plus
  `--status-running` and `--status-neutral` (draft with a dashed border, archived with a
  solid one).
- Quality, each with a `-bg` tint: `--quality-good`, `--quality-suspect`, `--quality-bad`.
  Always show a quality glyph (✓ ! ✕) and a label. Color alone is insufficient.
- Charts: `--chart-1` … `--chart-8`, `--chart-axis`, `--chart-grid`. Light slots are
  `#2a78d6 #3a8f00 #d6409f #b8860b #7c4dff #8a6a00 #00879e #e34948`; dark slots are
  `#3a84dc #44a828 #d0529f #b98c0c #8b73ec #9c7d16 #189bb6 #dd5252`. Assign slots by plot
  order within each chart, starting with `--chart-1`. The slots never follow a global run
  identity because no eight-color set passes a color vision test for every pair.
  Every chart requires a legend or direct labels. If you change a slot, rerun the validator
  command in the `globals.css` comment.

`shadcn/no-raw-colors` in `frontend/eslint.config.mjs` rejects Tailwind palette colors anywhere
in `frontend/src`.

`frontend/src/lib/status.ts` is the only place that maps run states to status and quality
tokens (`RUN_STATUS_META`, `QUALITY_META`).

## Surfaces with exports

The frontend team built the surfaces from Claude Design specs. The specs are in
`claude-design-pack/exports/`.

| Directory | Surface | Route |
|---|---|---|
| `design-system/` | foundations plus the components Run detail established | — |
| `run-detail/` | Run detail | `/runs/[id]` |
| `compare/` | Compare workspace | `/analytics/compare` |
| `runs-list/` | Runs library | `/runs` |

Each surface directory holds the canonical canvas HTML export and the `.jsx` and `.css`
that it renders from. Its `png/` directory holds renders at 1440 light, 1440 dark, 1024
and 375, plus each requested state. Its `spec.md` contains the spec artboard as text.

`design-system/` holds the system rules in `readme.md`, the tokens in `tokens/*.css` and
one directory per component. Each component directory holds its `.jsx`, `.d.ts`,
`.prompt.md` and preview card. Each surface export keeps the design system it used when
Claude Design created the surface in `_ds/`. The `run-detail/_ds/` directory keeps the
earlier version with foundations only.

Every value in a `spec.md` is a token or a token multiple, in CSS px at 1×. Follow the
spec where it differs from the issue that requested it.

- Type gives the four sizes and where to use them.
- Spacing gives the values for each slot on the 4px grid.
- Geometry gives panel or row dimensions at each breakpoint.
- Tokens by element gives the token to copy for each part.
- Parts names the shadcn, Radix, TanStack or ECharts part to use for each element.
- Behavior states the rules for screen states, the cursor, footnotes and banners.

Other surfaces (dashboard, data library, upload, auth) have no export; they reuse the
design-system components.

## Changing a surface

1. Read the surface's `spec.md` and, for a component, its `.prompt.md` under
   `exports/design-system/components/`.
2. Take every color from a token in `frontend/src/globals.css`.
3. If none fits, add a named semantic token in the same PR.
4. Keep hex literals out of `frontend/src`.
5. Compose the surface from existing components (`frontend/src/components`, `frontend/src/components/ui`).
6. Extend `cva` variants without overriding class names.
7. Check the surface in light and dark at 1440, 1024 and 375.
8. Check that the page has no horizontal scroll.

`claude-design-pack/brand/` holds the mark SVGs. The `fermplot-mark-c*.svg` files use the
Direction C colors. The `fermplot-mark*.svg` files carry the older purple accent.
