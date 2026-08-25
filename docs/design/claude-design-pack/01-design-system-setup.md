# 01 — Design system setup (claude.ai/design → Design systems → New design system)

> **Superseded 2026-08-25 for the Direction C build** — the attachments and prompt below were
> for *deriving* a direction from the logo and the current product. The direction is now
> decided and validated; create the system per `06-surface-projects-direction-c.md` → "Step 1"
> (tokens + teal marks only, **no product screenshots** — they anchor the system to the look
> being replaced). The validation checklist and the `/design-sync` notes below still apply.

Anthropic's own advice: *"Include real examples, not just specs."* and *"Design system import is only as good as its source."* Our source is thin (stock shadcn tokens + one PNG logo), so the setup prompt has to carry the identity. Expect ~45–60 min including validation.

## Attach (in this order)

1. `brand/fermplot_logo.png` — the only brand asset. Ask for an SVG re-draw as part of the system.
2. `tokens/globals.css` — say explicitly: *"these are the unedited shadcn defaults; keep the token **names**, replace the **values**."*
3. Four screenshots, no more: `screens/03d-run-data-chart.png`, `screens/02-runs-list.png`, `screens/05e-compare-grid-view.png`, `screens/14g-dashboard-light-mode.png` — labelled as *"current product, for layout/density context only — this is the look we are leaving."*
4. Optional: `brand/landing-og.png` (marketing site) labelled *"the marketing site uses a third, unrelated palette (stone + emerald); reconcile toward the logo, not toward this."*
5. GitHub: link the **frontend subfolder**, not the repo root, if the repo is reachable to your account: `…/fermplot-redesign/tree/main/frontend`.

## Prompt to paste

```
Company: fermPlot — "bioprocess data, plotted." A web app where bioprocess scientists and
technicians upload bioreactor/AMBR CSV exports and get interactive time-series plots,
run-to-run comparison, curated measurements with quality flags, and exportable bundles.
Wordmark is always "fermPlot" (lowercase f, capital P).

Users: bioprocess scientists, process engineers and technicians at biotech companies,
working at a desk with a large monitor for hours (dense, calm, precise), occasionally on a
laptop at the bench. They read dozens of runs a day; they trust numbers, units, and
provenance; they distrust anything that looks like a marketing dashboard.

Design language we want (derive everything from the logo):
- The mark is a stylised fermenter vessel filled with aqua liquid, with sampling tubes
  leading to coloured data points. Its exact colours: aqua #5CC6B1 (primary), teal #58BEB6,
  spring green #6DCB94, deep teal #4BA492, orange #DD7733 (two accent points), ink navy
  #283749, slate #959CA5 (tubing outlines). Build the palette from these.
- Neutrals must be hue-biased toward the ink navy / teal, never chroma-zero grey.
- Aqua is the brand colour. On light grounds use deep teal for text/controls so contrast
  passes WCAG 2.2 AA; aqua itself is for fills, highlights, focus and the dark-theme accent.
- Orange is the single "attention" accent — run events, phase markers, the one primary CTA
  per screen. Never as a warning colour; warning gets its own amber slot.
- Semantic slots (all missing today, all required): success, warning, error, info. Plus a
  three-value quality scale good / suspect / bad that must be legible without colour
  (icon + label), because quality is the product's central trust concept.
- A categorical chart palette of 12 distinguishable series colours that works in both themes,
  plus a per-metric-family palette (growth / metabolites / process / gases).
- Light AND dark themes are first-class; dark is the one scientists use at the bench.

Typography: propose a pairing that reads as a scientific instrument, not a SaaS landing
page — a sans with real numerals and tabular figures for data, a monospace for IDs, hashes,
units and code-like values, and a display weight for run names and page titles. Body size
is 14px (the app is dense); captions 12px; hero numbers 30px. Do NOT propose Inter,
Roboto, Arial, system-ui, or Space Grotesk. Geist is the current (unrendered) choice; you
may keep it if you argue for it, but prefer something with more character. All fonts must
be on Google Fonts or self-hostable.

Components: the app is built on shadcn/ui (new-york) + Radix + Tailwind v4 + ECharts +
AG Grid. Keep the shadcn token names (--background, --card, --primary, --muted, --sidebar-*,
--chart-1..5, --radius, etc.) so the redesign maps 1:1 to code, but define new values.
Define: Button (primary / secondary / ghost / destructive, 3 sizes), Badge with real
variants for run status (draft, pending, running, completed, failed, aborted, archived),
quality (good / suspect / bad), validation severity (info / warn / error) and freshness
(stale), Card, Tabs, Table (dense, sortable headers, tabular numerals, sticky header),
Page header, Empty state (one treatment), Alert/Banner, Toast, Dialog vs Sheet rules,
Sidebar (icon-rail collapse, not hidden), Command palette, KPI tile with sparkline,
Chart frame (legend placement, axis rules, downsample notice).
Icon set: one library only — Tabler (currently 74% of usage).
Radius: pick one scale and state it (currently 0.625rem everywhere, which reads "template").
Shadows: minimal; borders carry structure. No gradients. No glassmorphism.

What we are NOT: not a marketing dashboard; no purple-blue gradients; no cream-and-serif
editorial look; no near-black-with-neon; no rounded cards with left accent stripes; no
emoji; no lorem; no fake data with round numbers; no centered hero layouts inside the app.

Deliver: colour tokens (light + dark, as the same shadcn variable names), type scale, spacing
and radius scale, the component set above with states, an SVG redraw of the logo plus a
locked-up wordmark, and a one-page "how to use" guide with the token names spelled out.
```

## Validate the generated system (highest failure rates first)

- **Typography** — check it didn't silently swap to a Google-Font lookalike of something licensed; check tabular numerals are on.
- **Colours** — every semantic slot: primary / success / warning / error / info, plus quality good/suspect/bad. Check dark-theme contrast of aqua on the navy-biased ground (aim ≥ 4.5:1 for text).
- **Components** — radius (it will default to 8px), icon set (it will default to Lucide — override to Tabler), shadow style (it loves `0 4px 12px rgba(0,0,0,.1)`).
- **Token names** — confirm it kept the shadcn variable names; that is what makes the handoff mechanical.

Flip **Published** when it's right. Then, when Claude gets something subtly wrong in a project, fix it in the design system's notes, not in a comment — comments fix one generation, the system fixes all future ones.

## Later: `/design-sync` (after the redesign is in code)

Your Claude Code build has `DesignSync` + `/design-sync` + `/design-login` (user-invocable; verified `list_projects` works from this machine → currently 0 design-system projects). What it does: bundles the repo's *compiled* React components (`_ds_bundle.js`), `.d.ts` props, per-component `.prompt.md` docs and preview cards into a design-system project, so Claude Design builds with fermPlot's real parts from then on. Two things it needs from this repo that don't exist yet:

1. A **bundlable component entry** — `frontend/src/components/ui` is an app folder, not a package. Add `frontend/src/design-system/index.ts` re-exporting the `ui/*` primitives and app components, and point `.design-sync/config.json` `pkg` at it (shape = `package`, no Storybook).
2. A **`conventions.md`** (2–4k chars) naming the token vocabulary (`bg-background`, `text-muted-foreground`, `var(--chart-1)`…), the provider wrapping (`ThemeProvider` class strategy, `QueryProvider`), where the truth lives (`app/globals.css`), and one idiomatic build snippet. Anthropic's rule: *"name the tokens and it uses tokens; leave the class vocabulary unnamed and it will invent its own."* Every name in it must exist in the built artifacts.

Budget: "up to a few hours" and significant tokens on the first sync, per Anthropic's own skill text. Known open bugs in `anthropics/claude-code`: #71738 (`/design-sync` missing from command list), #75024 (`/design-login` catch-22 outside an interactive terminal) — run it from a real terminal.
