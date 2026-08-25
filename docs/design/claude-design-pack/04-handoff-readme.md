# 04 — Handoff README (give this to Claude Code with every exported design)

```
You are implementing a design exported from Claude Design into fermplot-redesign/frontend.

Stack: Next.js 15.3 app router, React 19, TypeScript strict (no `any`), Tailwind v4
(`@theme inline` in src/app/globals.css), shadcn/ui new-york primitives in
src/components/ui, Radix, TanStack Query 5, ECharts 5 (echarts-for-react), AG Grid 33
(runs table only), next-themes class strategy (.dark), Tabler icons (@tabler/icons-react).
Gates: `make ci` (or `make ci-fast` without services). File naming: component-name.tsx,
use-hook-name.ts. Server Components by default. Zod-validate external data.

Tokens are the source of truth. Do NOT hard-code hex codes from the design HTML. Map every
colour to a token in globals.css (keep the shadcn variable names; update values). If the
design uses a colour that is not in the tokens, add it as a named semantic token
(--success, --warning, --info, --quality-good/suspect/bad) in the same PR and say so.
Chart series colours come from --chart-* tokens (extend to 12) and must re-theme in dark
mode — no hex arrays in chart option builders (there are three today; remove them).

Compose from existing components — do not render the design 1:1 in raw HTML. Extend the
cva variants on Button/Badge (add status, quality, severity, stale variants) instead of
className overrides. Create the missing primitives the design needs (PageHeader,
EmptyState, Alert, Command palette already exists, Sheet exists) once, in
src/components/ui or src/components, and reuse them everywhere.

Fonts: apply the chosen font via next/font/google and put the variable classes on <html>,
not <body> — Tailwind preflight reads --font-sans on html, which is why Geist never rendered.

Interactions to preserve: ⌘K search, ⌘B sidebar, run-detail tab state in the URL (?tab=),
compare state in the URL (?runs=&view=), AG Grid column defs for /runs, ECharts brush /
dataZoom / connect for synchronised grids, react-window virtualisation in compare grid.

Accessibility: focus-visible ring token, WCAG 2.2 AA, aria-label on icon buttons, status
= text + icon, charts get a text summary + table alternative, prefers-reduced-motion.

Responsive: 1440 / 1024 / 375. Never a horizontal page scroll; wide tables scroll inside
their container with a sticky first column.

Do not change the design. If something looks wrong or is not implementable, flag it in
the PR description and ask.

Definition of done: renders at 375/1024/1440 without horizontal scroll; light and dark
both checked; `make ci` green; before/after screenshots at all three widths in the PR;
no new hex literals in src (grep `#[0-9a-fA-F]{6}`); no lucide imports added;
data-testid on new interactive elements.

Questions to answer before coding: what is the loading state, the empty state, the error
state, and the permission-denied state for this screen? The design shows the success
path only unless stated.
```
