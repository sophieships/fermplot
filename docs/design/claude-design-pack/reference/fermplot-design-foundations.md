# fermPlot — Design Foundations & Surface Inventory

**Purpose:** the complete design-system + surface reference for a redesign of the fermPlot web app, packaged for Anthropic's Claude Design tool.

| | |
|---|---|
| **Product** | fermPlot — bioprocess / fermentation data platform (runs, experiments, measurements, metrics, analytics, data library) |
| **App repo** | `~/repos/fermplot-redesign` — origin `https://github.com/sophieships/fermplot-redesign` |
| **Brand repo** | `~/repos/fermplot-landing-spa` — marketing site, `https://fermplot.com` |
| **Prod beta** | `https://beta.fermplot.com` |
| **Stack** | Next.js 15.3.2 (app router) · React 19 · Tailwind CSS v4 · shadcn/ui (new-york) · Radix UI · TanStack Query v5 · ECharts 5.6 · AG Grid Community 33.3 · next-themes 0.4 · sonner 2.0 · zod 3.25 |
| **Audit date** | 2026-08-24 |
| **Frontend source** | `~/repos/fermplot-redesign/frontend/src` (~19,770 lines across non-test `.ts`/`.tsx`) |

Companion files shipped next to this report:

- `src/` — verbatim copies of `globals.css`, `components.json`, layouts, sidebar/nav, `button.tsx`, `badge.tsx`, `card.tsx`, chart option builders, theme provider/toggle.
- `brand/` — `fermplot_logo.png` (app + landing favicon/wordmark mark), `landing-og.png`, `apple-touch-icon.png`, `fermPlot_graph.png`, `fermPlot_dashboard.png`, `user-avatar.svg`.

### Contents

| § | Section | What's in it |
|---|---|---|
| **0** | Executive orientation | The one-paragraph read |
| **A** | [Design tokens](#a-design-tokens) | `globals.css` verbatim · light + dark token tables with hex · radius · shadows · spacing · z-index · breakpoints · `components.json` |
| **B** | [Typography](#b-typography) | Geist / Geist Mono · scale · weights · heading drift · mono · tabular-nums |
| **C** | [Colour](#c-colour) | Brand palette extracted from the logo · marketing palette · brand copy · semantic gaps · dark-mode status |
| **D** | [Component inventory](#d-component-inventory) | 22 shadcn primitives · 28 app components · cva variants · icon-set split · duplicates |
| **E** | [Layout shell](#e-layout-shell) | Route groups · sidebar geometry + full nav model · top bar · workspace switcher · responsive behaviour · shortcuts |
| **F** | [Route & surface inventory](#f-route--surface-inventory) | All 22 surfaces, one by one: data, actions, states, modals · `features/*` map |
| **G** | [Data-visualisation surfaces](#g-data-visualisation-surfaces) | ECharts specs · the three palettes · plot builder · AG Grid · every status→colour mapping |
| **H** | [Existing design intent](#h-existing-design-intent) | The one visual-design sentence · the a11y bar · Artifact proposals · contracts · open issues |
| **I** | [Inconsistencies and debt](#i-inconsistencies-and-debt-a-redesign-should-fix) | 15 ranked findings with counts |
| **J** | [Domain glossary](#j-domain-glossary) | Every term + every enum's exact values |
| **K** | [Packaging notes for Claude Design](#k-packaging-notes-for-claude-design) | The distilled design-system payload · screenshots to capture · prompts |

---

## 0. Executive orientation

fermPlot's UI is **un-branded stock shadcn/ui**. The token file is the unedited shadcn `new-york` / `neutral` scaffold: every surface colour is achromatic OKLCH (chroma `0`), so the entire product is pure greyscale except the five default shadcn chart colours and a handful of hand-written Tailwind `green-*`/`red-*` literals. The brand's actual identity — a teal/aqua fermenter mark with orange and spring-green accents — exists **only** in `fermplot_logo.png` and in the marketing site, and has never been translated into a token. That is the single largest opportunity for the redesign.

The app is architecturally sound (feature folders, a shared `PageContainer` gutter, a real app shell, a theme provider with a working three-state toggle) but carries visible token debt: two icon libraries, an undefined CSS variable driving the header height, six different page-heading treatments, and a chart palette that does not react to dark mode.

---

## A. Design tokens

### A.1 `frontend/src/app/globals.css` — FULL FILE, VERBATIM

Path: `~/repos/fermplot-redesign/frontend/src/app/globals.css` (125 lines — this is the **only** CSS file in `src`; `find src -name '*.css'` returns exactly one result).

```css
@import "tailwindcss";
@import "tw-animate-css";

/* Exclude perf result JSON from Tailwind content scanning (#272) */
@source not "../../scripts/performance/results";

@custom-variant dark (&:is(.dark *));

@theme inline {
  --color-background: var(--background);
  --color-foreground: var(--foreground);
  --font-sans: var(--font-geist-sans);
  --font-mono: var(--font-geist-mono);
  --color-sidebar-ring: var(--sidebar-ring);
  --color-sidebar-border: var(--sidebar-border);
  --color-sidebar-accent-foreground: var(--sidebar-accent-foreground);
  --color-sidebar-accent: var(--sidebar-accent);
  --color-sidebar-primary-foreground: var(--sidebar-primary-foreground);
  --color-sidebar-primary: var(--sidebar-primary);
  --color-sidebar-foreground: var(--sidebar-foreground);
  --color-sidebar: var(--sidebar);
  --color-chart-5: var(--chart-5);
  --color-chart-4: var(--chart-4);
  --color-chart-3: var(--chart-3);
  --color-chart-2: var(--chart-2);
  --color-chart-1: var(--chart-1);
  --color-ring: var(--ring);
  --color-input: var(--input);
  --color-border: var(--border);
  --color-destructive: var(--destructive);
  --color-accent-foreground: var(--accent-foreground);
  --color-accent: var(--accent);
  --color-muted-foreground: var(--muted-foreground);
  --color-muted: var(--muted);
  --color-secondary-foreground: var(--secondary-foreground);
  --color-secondary: var(--secondary);
  --color-primary-foreground: var(--primary-foreground);
  --color-primary: var(--primary);
  --color-popover-foreground: var(--popover-foreground);
  --color-popover: var(--popover);
  --color-card-foreground: var(--card-foreground);
  --color-card: var(--card);
  --radius-sm: calc(var(--radius) - 4px);
  --radius-md: calc(var(--radius) - 2px);
  --radius-lg: var(--radius);
  --radius-xl: calc(var(--radius) + 4px);
}

:root {
  --radius: 0.625rem;
  --background: oklch(1 0 0);
  --foreground: oklch(0.145 0 0);
  --card: oklch(1 0 0);
  --card-foreground: oklch(0.145 0 0);
  --popover: oklch(1 0 0);
  --popover-foreground: oklch(0.145 0 0);
  --primary: oklch(0.205 0 0);
  --primary-foreground: oklch(0.985 0 0);
  --secondary: oklch(0.97 0 0);
  --secondary-foreground: oklch(0.205 0 0);
  --muted: oklch(0.97 0 0);
  --muted-foreground: oklch(0.556 0 0);
  --accent: oklch(0.97 0 0);
  --accent-foreground: oklch(0.205 0 0);
  --destructive: oklch(0.577 0.245 27.325);
  --border: oklch(0.922 0 0);
  --input: oklch(0.922 0 0);
  --ring: oklch(0.708 0 0);
  --chart-1: oklch(0.646 0.222 41.116);
  --chart-2: oklch(0.6 0.118 184.704);
  --chart-3: oklch(0.398 0.07 227.392);
  --chart-4: oklch(0.828 0.189 84.429);
  --chart-5: oklch(0.769 0.188 70.08);
  --sidebar: oklch(0.985 0 0);
  --sidebar-foreground: oklch(0.145 0 0);
  --sidebar-primary: oklch(0.205 0 0);
  --sidebar-primary-foreground: oklch(0.985 0 0);
  --sidebar-accent: oklch(0.97 0 0);
  --sidebar-accent-foreground: oklch(0.205 0 0);
  --sidebar-border: oklch(0.922 0 0);
  --sidebar-ring: oklch(0.708 0 0);
}

.dark {
  --background: oklch(0.145 0 0);
  --foreground: oklch(0.985 0 0);
  --card: oklch(0.205 0 0);
  --card-foreground: oklch(0.985 0 0);
  --popover: oklch(0.205 0 0);
  --popover-foreground: oklch(0.985 0 0);
  --primary: oklch(0.922 0 0);
  --primary-foreground: oklch(0.205 0 0);
  --secondary: oklch(0.269 0 0);
  --secondary-foreground: oklch(0.985 0 0);
  --muted: oklch(0.269 0 0);
  --muted-foreground: oklch(0.708 0 0);
  --accent: oklch(0.269 0 0);
  --accent-foreground: oklch(0.985 0 0);
  --destructive: oklch(0.704 0.191 22.216);
  --border: oklch(1 0 0 / 10%);
  --input: oklch(1 0 0 / 15%);
  --ring: oklch(0.556 0 0);
  --chart-1: oklch(0.488 0.243 264.376);
  --chart-2: oklch(0.696 0.17 162.48);
  --chart-3: oklch(0.769 0.188 70.08);
  --chart-4: oklch(0.627 0.265 303.9);
  --chart-5: oklch(0.645 0.246 16.439);
  --sidebar: oklch(0.205 0 0);
  --sidebar-foreground: oklch(0.985 0 0);
  --sidebar-primary: oklch(0.488 0.243 264.376);
  --sidebar-primary-foreground: oklch(0.985 0 0);
  --sidebar-accent: oklch(0.269 0 0);
  --sidebar-accent-foreground: oklch(0.985 0 0);
  --sidebar-border: oklch(1 0 0 / 10%);
  --sidebar-ring: oklch(0.556 0 0);
}

@layer base {
  * {
    @apply border-border outline-ring/50;
  }
  body {
    @apply bg-background text-foreground;
  }
}
```

### A.2 Token table — light theme (`:root`, globals.css:49-82)

Every value below is **achromatic** (`oklch(L 0 0)`) except `--destructive` and the five chart colours. Hex/sRGB equivalents are given for the design tool.

| Token | OKLCH | ≈ sRGB hex | Role |
|---|---|---|---|
| `--background` | `oklch(1 0 0)` | `#FFFFFF` | page ground |
| `--foreground` | `oklch(0.145 0 0)` | `#0A0A0A` | body text |
| `--card` | `oklch(1 0 0)` | `#FFFFFF` | card ground |
| `--card-foreground` | `oklch(0.145 0 0)` | `#0A0A0A` | card text |
| `--popover` | `oklch(1 0 0)` | `#FFFFFF` | menu / dialog ground |
| `--popover-foreground` | `oklch(0.145 0 0)` | `#0A0A0A` | menu text |
| `--primary` | `oklch(0.205 0 0)` | `#1A1A1A` | primary button ground (near-black) |
| `--primary-foreground` | `oklch(0.985 0 0)` | `#FAFAFA` | primary button text |
| `--secondary` | `oklch(0.97 0 0)` | `#F5F5F5` | secondary button ground |
| `--secondary-foreground` | `oklch(0.205 0 0)` | `#1A1A1A` | secondary button text |
| `--muted` | `oklch(0.97 0 0)` | `#F5F5F5` | muted surfaces, tab list, `kbd` |
| `--muted-foreground` | `oklch(0.556 0 0)` | `#737373` | secondary/caption text |
| `--accent` | `oklch(0.97 0 0)` | `#F5F5F5` | hover ground, skeleton ground |
| `--accent-foreground` | `oklch(0.205 0 0)` | `#1A1A1A` | hover text |
| `--destructive` | `oklch(0.577 0.245 27.325)` | `≈ #E7000B` | error/destructive (only chromatic semantic token) |
| `--border` | `oklch(0.922 0 0)` | `#EBEBEB` | all hairlines |
| `--input` | `oklch(0.922 0 0)` | `#EBEBEB` | input border |
| `--ring` | `oklch(0.708 0 0)` | `#A1A1A1` | focus ring |
| `--chart-1` | `oklch(0.646 0.222 41.116)` | `≈ #E76E1F` | series 1 — orange |
| `--chart-2` | `oklch(0.6 0.118 184.704)` | `≈ #2A9187` | series 2 — teal |
| `--chart-3` | `oklch(0.398 0.07 227.392)` | `≈ #2C5468` | series 3 — deep slate-blue |
| `--chart-4` | `oklch(0.828 0.189 84.429)` | `≈ #E8C468` | series 4 — amber |
| `--chart-5` | `oklch(0.769 0.188 70.08)` | `≈ #EBA23C` | series 5 — gold |
| `--sidebar` | `oklch(0.985 0 0)` | `#FAFAFA` | sidebar ground |
| `--sidebar-foreground` | `oklch(0.145 0 0)` | `#0A0A0A` | sidebar text |
| `--sidebar-primary` | `oklch(0.205 0 0)` | `#1A1A1A` | avatar fallback ground, nav badge |
| `--sidebar-primary-foreground` | `oklch(0.985 0 0)` | `#FAFAFA` | avatar fallback text |
| `--sidebar-accent` | `oklch(0.97 0 0)` | `#F5F5F5` | active/hover nav item |
| `--sidebar-accent-foreground` | `oklch(0.205 0 0)` | `#1A1A1A` | active nav text |
| `--sidebar-border` | `oklch(0.922 0 0)` | `#EBEBEB` | sidebar hairline |
| `--sidebar-ring` | `oklch(0.708 0 0)` | `#A1A1A1` | sidebar focus ring |

### A.3 Token table — dark theme (`.dark`, globals.css:84-116)

| Token | OKLCH | ≈ sRGB hex | Note vs light |
|---|---|---|---|
| `--background` | `oklch(0.145 0 0)` | `#0A0A0A` | inverted |
| `--foreground` | `oklch(0.985 0 0)` | `#FAFAFA` | inverted |
| `--card` / `--popover` | `oklch(0.205 0 0)` | `#1A1A1A` | raised, unlike light where card == background |
| `--card-foreground` / `--popover-foreground` | `oklch(0.985 0 0)` | `#FAFAFA` | |
| `--primary` | `oklch(0.922 0 0)` | `#EBEBEB` | inverted — primary button becomes near-white |
| `--primary-foreground` | `oklch(0.205 0 0)` | `#1A1A1A` | |
| `--secondary` / `--muted` / `--accent` | `oklch(0.269 0 0)` | `#232323` | |
| `--secondary-foreground` / `--accent-foreground` | `oklch(0.985 0 0)` | `#FAFAFA` | |
| `--muted-foreground` | `oklch(0.708 0 0)` | `#A1A1A1` | |
| `--destructive` | `oklch(0.704 0.191 22.216)` | `≈ #FF6467` | lighter, warmer |
| `--border` | `oklch(1 0 0 / 10%)` | `rgba(255,255,255,.10)` | **alpha**, not solid |
| `--input` | `oklch(1 0 0 / 15%)` | `rgba(255,255,255,.15)` | **alpha** |
| `--ring` | `oklch(0.556 0 0)` | `#737373` | |
| `--chart-1` | `oklch(0.488 0.243 264.376)` | `≈ #3C4FCB` | **entirely different hue set from light** — indigo |
| `--chart-2` | `oklch(0.696 0.17 162.48)` | `≈ #00BB7E` | green |
| `--chart-3` | `oklch(0.769 0.188 70.08)` | `≈ #EBA23C` | gold |
| `--chart-4` | `oklch(0.627 0.265 303.9)` | `≈ #A855D6` | violet |
| `--chart-5` | `oklch(0.645 0.246 16.439)` | `≈ #F2385A` | crimson |
| `--sidebar` | `oklch(0.205 0 0)` | `#1A1A1A` | |
| `--sidebar-primary` | `oklch(0.488 0.243 264.376)` | `≈ #3C4FCB` | **the only chromatic sidebar token in the app** — the avatar fallback goes indigo in dark, near-black in light |
| `--sidebar-accent` | `oklch(0.269 0 0)` | `#232323` | |
| `--sidebar-border` / `--sidebar-ring` | `oklch(1 0 0 / 10%)` / `oklch(0.556 0 0)` | | |

> **Redesign flag.** The light and dark chart ramps share no hues. A series that is orange in light mode is indigo in dark mode. Since the chart code never reads these variables anyway (§C.4), the ramps are effectively dead tokens today — but they are what a design tool would import as "the chart palette".

### A.4 Radius scale (globals.css:43-46, 50)

Base: `--radius: 0.625rem` = **10px**.

| Tailwind class | CSS | px |
|---|---|---|
| `rounded-sm` | `calc(var(--radius) - 4px)` | **6px** |
| `rounded-md` | `calc(var(--radius) - 2px)` | **8px** |
| `rounded-lg` | `var(--radius)` | **10px** |
| `rounded-xl` | `calc(var(--radius) + 4px)` | **14px** |
| `rounded-full` | Tailwind default | 9999px |

Observed usage frequency across all `.tsx` (`grep -c` on `rounded*`): `rounded-md` **57**, `rounded-lg` **28**, `rounded-full` **15**, bare `rounded` **15**, `rounded-sm` **6**, `rounded-xl` **2**, `rounded-none` 2, `rounded-xs` 1, `rounded-r-md` 1, `rounded-l-md` 1.

- `Card` uses `rounded-xl` (14px) — `components/ui/card.tsx:10`.
- `Button`/`Input`/`Badge` use `rounded-md` (8px) — `button.tsx:8`, `input.tsx:11`, `badge.tsx:8`.
- `SidebarInset` (the whole content panel) uses `rounded-xl` at `md`, `rounded-none` at `2xl` — `ui/sidebar.tsx:117-119`.
- Bare `rounded` (Tailwind's 4px default, **not** a token) appears 15 times — a token leak.

### A.5 Shadows

No custom shadow tokens are defined. Only Tailwind defaults are used.

| Class | Count | Where |
|---|---|---|
| `shadow-xs` | 11 | `Button` (all filled variants), `Input`, `SidebarInput` |
| `shadow` (default) | 11 | ad-hoc |
| `shadow-sm` | 8 | `Card` (`card.tsx:10`), `SidebarInset` inset variant, active tab trigger |
| `shadow-none` | 4 | overrides |
| `shadow-lg` | 4 | ad-hoc |
| `shadow-md` | 3 | ad-hoc |

One hand-rolled shadow used as a border: `shadow-[0_0_0_1px_hsl(var(--sidebar-border))]` — `ui/sidebar.tsx:150` (`sidebarMenuButtonVariants` `outline` variant). This is **broken under Tailwind v4 + OKLCH**: `--sidebar-border` is an `oklch()` value, so wrapping it in `hsl()` produces an invalid colour. The variant is unused in the app, so it does not currently render.

### A.6 Spacing conventions

Tailwind v4 default 4px spacing scale (`--spacing(n)` = `n × 0.25rem`). Usage frequency:

**Gaps:** `gap-2` **114** · `gap-4` **39** · `gap-3` **26** · `gap-1` **21** · `gap-6` **8** · `gap-1.5` **7** · `gap-2.5` 1 · `gap-0` 1.
**Padding (top 12):** `py-2` 22 · `px-3` 20 · `px-4` 18 · `p-4` 18 · `px-2` 14 · `px-6` 12 · `p-3` 12 · `py-1.5` 11 · `p-0` 11 · `p-2` 9 · `py-16` 8 · `p-6` 8.

**The one canonical layout rule** is `PageContainer` — `components/page-container.tsx:18-33`:

```
w-full min-w-0 px-4 py-6 lg:px-6 2xl:px-8
```

plus an optional `fill` mode adding `flex min-h-0 flex-1 flex-col` for pages that own their own scrolling (the runs table, the metrics list). Its docblock (page-container.tsx:4-16) records the debt it was created to fix: pages previously used `p-6`, `p-4 md:p-8`, and `container mx-auto` interchangeably.

The `SiteHeader` gutter matches it: `px-4 py-2 lg:px-6 2xl:px-8` — `components/site-header.tsx:60`.

**There is no max-width.** `PageContainer` is `w-full`; content spans the full inset panel at any viewport. On a 2560px display the runs table and comparison charts run edge to edge. `SidebarInset` deliberately drops its outer margin and rounding at `2xl` "for more canvas" (`ui/sidebar.tsx:118-119`).

**PageContainer is not universal.** Missing from: `features/comparison/comparison-view.tsx` (the 1,158-line Compare surface — the app's largest), and from every `ComingSoon` page (`equipment`, `projects`, `reports`, `team`), which use their own `p-8`.

### A.7 Z-index

Only three values are ever used. All from `grep -oE '\bz-(\[..\]|[0-9]+|auto)'` across `.tsx`, tests excluded:

| Value | Count | Locations |
|---|---|---|
| `z-50` | 9 | `ui/sheet.tsx:33,56` · `ui/tooltip.tsx:45,51` · `ui/dialog.tsx:33,52` · `ui/select.tsx:58` · `ui/dropdown-menu.tsx:36,204` |
| `z-10` | 4 | `ui/sidebar.tsx:204` (fixed sidebar) · `ui/toggle-group.tsx:58` (×2) · `components/dashboard/sortable-widget.tsx:40` (drag) |
| `z-20` | 2 | `ui/sidebar.tsx:261` (sidebar rail) · `features/runs/components/selection-toolbar.tsx:35` (sticky bulk-action bar) |

No z-index scale token exists; there are no stacking collisions today, but nothing documents the intended ladder. A redesign should name them (`--z-sticky: 20`, `--z-overlay: 50`).

### A.8 Breakpoints

Tailwind v4 defaults, unmodified (no `@theme` breakpoint overrides anywhere):

| Prefix | min-width | Usage count in `.tsx` |
|---|---|---|
| `sm` | 640px | **46** |
| `md` | 768px | **21** |
| `lg` | 1024px | **27** |
| `xl` | 1280px | **10** |
| `2xl` | 1536px | **7** |

The JS mobile breakpoint is separate: `hooks/use-mobile.ts` switches at **768px** (matching `md`), and drives whether the sidebar renders as a `Sheet` and whether the `NavUser` dropdown opens `top` vs `right` (`components/nav-user.tsx:168`). Some toolbars degrade earlier at `sm` — documented in `features/runs/components/assays-tab.tsx:3-8`.

Container queries are in use in one place: `@container/card-header` — `components/ui/card.tsx:23`.

### A.9 `components.json` (shadcn config) — VERBATIM

Path: `~/repos/fermplot-redesign/frontend/components.json`

```json
{
  "$schema": "https://ui.shadcn.com/schema.json",
  "style": "new-york",
  "rsc": true,
  "tsx": true,
  "tailwind": {
    "config": "",
    "css": "src/app/globals.css",
    "baseColor": "neutral",
    "cssVariables": true,
    "prefix": ""
  },
  "aliases": {
    "components": "@/components",
    "utils": "@/lib/utils",
    "ui": "@/components/ui",
    "lib": "@/lib",
    "hooks": "@/hooks"
  },
  "iconLibrary": "lucide"
}
```

| Field | Value | Consequence |
|---|---|---|
| `style` | `new-york` | tighter shadcn variant — smaller radii, `shadow-xs`, smaller icons |
| `baseColor` | `neutral` | **pure grey, chroma 0** — the reason the whole app is achromatic |
| `cssVariables` | `true` | tokens live in `globals.css`, so a rebrand is a single-file edit |
| `tailwind.config` | `""` | Tailwind v4, CSS-first — there is **no** `tailwind.config.ts` in the repo |
| `iconLibrary` | `lucide` | contradicted in practice: 42 files import `@tabler/icons-react` vs 15 lucide (§D.4) |

---

## B. Typography

### B.1 Font families — `next/font/google`

`frontend/src/app/layout.tsx:2, 9-17, 34`:

```tsx
import { Geist, Geist_Mono } from 'next/font/google';

const geistSans = Geist({ variable: '--font-geist-sans', subsets: ['latin'] });
const geistMono = Geist_Mono({ variable: '--font-geist-mono', subsets: ['latin'] });
...
<body className={`${geistSans.variable} ${geistMono.variable} antialiased`}>
```

| | |
|---|---|
| **Sans** | **Geist** (Vercel), variable font, `latin` subset, full weight axis 100–900 available |
| **Mono** | **Geist Mono**, variable, `latin` subset |
| **Wiring** | `--font-geist-sans` / `--font-geist-mono` → `--font-sans` / `--font-mono` in `@theme inline` (globals.css:12-13) |
| **Weights requested** | none specified → Next serves the **variable** font, so all weights are available at no extra cost |
| **Smoothing** | `antialiased` on `<body>` |
| **Fallback** | none declared beyond Tailwind's default stack |

The **landing site uses the same two fonts** (`fermplot-landing-spa/src/app/layout.tsx:2, 5-13`) — but then overrides `body` to `font-family: Arial, Helvetica, sans-serif` in its own `globals.css:31`, so the marketing site actually renders in Arial while loading Geist. Brand-consistency bug worth noting: **fermPlot's marketing site and app do not currently share a rendered typeface.**

### B.2 Type scale in use

Measured by frequency of Tailwind `text-*` classes across all non-test `.tsx`:

| Class | Size / line-height | Count | Role |
|---|---|---|---|
| `text-sm` | 14px / 20px | **190** | the app's true body size — nearly everything |
| `text-xs` | 12px / 16px | **88** | metadata, captions, table sub-labels, badges, role labels |
| `text-2xl` | 24px / 32px | **11** | most page titles |
| `text-lg` | 18px / 28px | **10** | section titles, brand wordmark in auth layout |
| `text-base` | 16px / 24px | **10** | sidebar wordmark, workspace status headings |
| `text-3xl` | 30px / 36px | **2** | Dashboard + Analytics page titles only |
| `text-xl` | 20px / 28px | **1** | "Run not found" heading |
| `text-6xl` | 60px | **1** | the `404` numeral, `app/not-found.tsx:24` |
| `text-[10px]` | arbitrary | 3 | `<kbd>` shortcut chips |
| `text-[11px]` | arbitrary | 2 | "WORKSPACE" / "PLATFORM ROLE" eyebrow labels in the user menu |

**Effective scale: 10 · 11 · 12 · 14 · 16 · 18 · 20 · 24 · 30 · 60.** Note there is no consistent display size — `text-3xl` appears twice, `text-xl` once, `text-6xl` once.

### B.3 Weights

| Class | Count | Role |
|---|---|---|
| `font-medium` (500) | **96** | the default emphasis weight — buttons, badges, table headers, active nav |
| `font-semibold` (600) | **27** | headings, card titles, wordmark, page title in header |
| `font-normal` (400) | 14 | explicit de-emphasis inside otherwise-bold contexts |
| `font-bold` (700) | 8 | only the 3xl/2xl page titles and the 404 |
| `font-mono` | 13 | see B.5 |

There is no `font-light`, `font-thin`, or `font-extrabold` anywhere. Effective weight set: **400 / 500 / 600 / 700**.

### B.4 Heading hierarchy — inconsistent (redesign target)

Semantic tags: `<h1>` ×9, `<h2>` ×7, `<h3>` ×19, `<h4>` ×1. **There is no `PageHeader` component.** Every page hand-rolls its title, producing six different treatments:

| Surface | Tag + classes | file:line |
|---|---|---|
| Dashboard | `<h2 className="text-3xl font-bold tracking-tight">` | `app/(dashboard)/page.tsx:57` |
| Analytics | `<h1 className="text-3xl font-bold tracking-tight">` | `features/analytics/analytics-view.tsx:8` |
| Compare | `<h1 className="text-2xl font-bold">` | `features/comparison/comparison-view.tsx:708` |
| Run detail | `<h1 className="min-w-0 max-w-full break-words text-2xl font-bold [overflow-wrap:anywhere]">` | `app/(dashboard)/runs/[id]/page.tsx:578-579` |
| Data Library | `<h1 className="text-2xl font-semibold tracking-tight">` | `features/data-library/data-library-view.tsx:252` |
| Metrics | `<h1 className="text-2xl font-semibold tracking-tight">` | `features/data-library/components/metrics-page.tsx:30` |
| Upload | `<h1 className="text-2xl font-semibold tracking-tight">` | `features/upload/upload-view.tsx:107` |
| Access Requests | `<h1 className="flex items-center gap-2 text-2xl font-semibold">` (+ a 24px icon) | `features/access-requests/access-requests-view.tsx:126-127` |
| Coming Soon pages | `<h2 className="text-2xl font-semibold">` | `components/coming-soon.tsx:29` |

Four distinct size/weight pairs (`3xl/bold`, `2xl/bold`, `2xl/semibold`, `2xl/semibold + icon`), an inconsistent `tracking-tight`, and the **Dashboard's title is an `<h2>` with no `<h1>` on the page** — an accessibility defect as well as a visual one.

Meanwhile the **app shell already renders a title** in `SiteHeader` (`components/site-header.tsx:65`, `truncate font-semibold`, ~16px) derived from the pathname. So most pages show their name **twice**: once in the header bar, once as a page heading. A redesign should decide which one owns it.

### B.5 Monospace usage

`font-mono` is applied in 13 non-test places, always for machine-generated strings:

| Use | file:line |
|---|---|
| Keyboard shortcut chips (`<kbd>`, `text-[10px]`) | `components/site-header.tsx:75` · `components/modals/keyboard-shortcuts-modal.tsx:65` · `features/runs/components/runs-empty-state.tsx:60` |
| Error messages in boundaries | `app/error.tsx:42` · `app/(dashboard)/analytics/error.tsx:45` · `components/feature-error-boundary.tsx:76` |
| Metric `code` (the stable metric identifier) | `features/data-library/components/metric-detail-panel.tsx:101` |
| Analysis warning codes (`text-xs`) | `features/runs/components/analysis-tab.tsx:143` |
| Curation action UUIDs (`break-all font-mono`) | `features/runs/components/curation-panel.tsx:115` |
| Upload result counts | `features/upload/components/file-upload.tsx:367, 376, 382, 396` |

### B.6 `tabular-nums` — under-used for a data product

Only **three** occurrences:

| Use | file:line |
|---|---|
| Ingestion-job row counts | `features/data-library/data-library-view.tsx:63, 116` |
| Facet bucket counts on Analytics | `features/analytics/components/facet-breakdown.tsx:38` |
| Sidebar nav badge (pending access-request count) | `components/ui/sidebar.tsx:544` |

**Not** applied to: the runs table (AG Grid) numeric columns, run duration, scale (L), measurement values in the Data tab, analysis result values, comparison statistics, or dashboard KPI tiles. For a bioprocess data platform where columns of numbers are the primary content, this is a significant legibility gap — every numeric column in the product should be tabular.

---

## C. Colour

### C.1 The brand palette (from the logo) — currently absent from the app

`frontend/public/fermplot_logo.png` is the only brand artefact in the app (2513×2871 PNG, also the favicon via `app/layout.tsx:22-24`). It depicts a stylised fermenter / U-tube vessel filled with aqua liquid, with sampling tubes leading to a scatter of coloured "data point" circles.

Exact colours, extracted by decoding the PNG and counting opaque pixels (top clusters, whites excluded):

| Swatch | Hex | Pixels @500px | Role in the mark |
|---|---|---|---|
| Aqua / mint | **`#5CC6B1`** | 15,026 | primary vessel fill — **the brand colour** |
| Teal | **`#58BEB6`** | 13,211 | second vessel fill / gradient partner |
| Spring green | **`#6DCB94`** | 1,230 | accent data points |
| Deep teal | **`#4BA492`** | 741 | shading, darker data points |
| Orange | **`#DD7733`** | 432 | the two contrast accent points |
| Ink navy | **`#283749`** | 363 | dark data points, the "text" colour of the mark |
| Slate grey | **`#959CA5`** / `#8E959F` | ~500 | tubing outlines |
| White | `#FFFFFF` | ground | |

Additional cluster tints observed: `#76CFBD`, `#9FDDD1`, `#C4EAE2` (light aqua tints), `#3B817D`, `#429D96` (deep teals).

**None of these appear anywhere in `globals.css` or in any component.** The logo is only ever rendered as a 20px or 28px `<Image>`:
- `components/app-sidebar.tsx:192-198` — 20×20, `!size-5`, beside the "fermPlot" wordmark
- `app/(auth)/layout.tsx:21` — 28×28, `size-7`, centred above the auth card
- `app/layout.tsx:22-24` — favicon

There is **no SVG** version of the logo in either repo, and **no wordmark asset** — "fermPlot" is always set as live text (`text-base font-semibold` in the sidebar, `text-lg` in the auth layout). Producing an SVG logo + a locked-up wordmark is a redesign prerequisite.

### C.2 The marketing site's palette (the closest thing to a brand system today)

`~/repos/fermplot-landing-spa` uses a **completely different** palette from both the app and the logo — Tailwind `stone` + `emerald`:

| Element | Class | Hex | file:line |
|---|---|---|---|
| CTA button ("Demo", "Try Our Demo") | `bg-emerald-500` → hover `bg-emerald-600` | `#10B981` → `#059669` | `Navbar.tsx:63, 93` · `HeroSection.tsx:16` |
| CTA focus ring | `focus:ring-emerald-400` | `#34D399` | `HeroSection.tsx:16` |
| Headings | `text-stone-800` | `#292524` | `HeroSection.tsx:6` · `AboutSection.tsx:40, 67, 84` · `ContactSection.tsx:13` |
| Body copy | `text-stone-600` | `#57534E` | `HeroSection.tsx:9` · `AboutSection.tsx:41, 68` |
| Nav links | `text-stone-600` → hover `text-stone-400` | `#57534E` → `#A8A29E` | `Navbar.tsx:54, 57` |
| Nav bar ground | `bg-white` + `shadow-sm`, `fixed top-0 z-50` | `#FFFFFF` | `Navbar.tsx:25` |
| Hero ground | `bg-stone-50` | `#FAFAF9` | `HeroSection.tsx:5` |
| About ground | `bg-stone-100` | `#F5F5F4` | `AboutSection.tsx:37` |
| Contact ground | `bg-stone-200` | `#E7E5E4` | `ContactSection.tsx:11` |
| Footer | `bg-stone-900 text-stone-300` | `#1C1917` / `#D6D3D1` | `Footer.tsx:3` |
| Section hairlines | `border-stone-300` | `#D6D3D1` | all sections |
| Image frames | `rounded-xl shadow-xl ring-1 ring-stone-300` | | `AboutSection.tsx:49, 62, 81` |
| Fallback CTA | `bg-stone-700` → `bg-stone-800` | `#44403C` → `#292524` | `ContactSection.tsx:27` |
| Meta `themeColor` | `#ffffff` | | `layout.tsx:53` |

**So fermPlot currently has three unrelated palettes:** achromatic neutral (app), stone + emerald (marketing), aqua + orange + navy (logo). Unifying them is the highest-leverage colour decision in the redesign — and the logo's aqua/teal is the natural anchor.

### C.3 Brand copy & voice (from the marketing site)

| Slot | Copy | file:line |
|---|---|---|
| Wordmark | **fermPlot** (lowercase f, capital P — always) | everywhere |
| Meta title | "fermPlot — bioprocess data, plotted" | `landing/src/app/layout.tsx:15` |
| Meta description | "Upload raw bioreactor / AMBR exports and get publication-quality interactive plots, replicate statistics and normalized tables — no Excel wrangling." | `landing/src/app/layout.tsx:16-17` |
| Title template | `%s · fermPlot` | `landing/src/app/layout.tsx:22` |
| Hero tagline | "Visualize and analyze your bioprocess data with ease." | `HeroSection.tsx:9-11` |
| Value prop 1 | "Streamline bioprocess data workflows" / "Working with fermPlot improves data processing times, increases data availability, and enable reproducible data processing." | `AboutSection.tsx:11-12` |
| Value prop 2 | "Create beautiful visualizations" / "fermPlot automatically produces interactive plots from your data. Choose which variables to plot from a dropdown menu." | `AboutSection.tsx:17-18` |
| CTA | "Try Our Demo" / "Demo" → `https://app.fermplot.com` | `HeroSection.tsx:18` · `Navbar.tsx:65` |
| Contact | `sophie@fermplot.com` | `ContactSection.tsx:3` |
| Footer | "© {year} fermPlot. All rights reserved." | `Footer.tsx:4` |
| OG image | `/og.png`, 1200×630, alt "fermPlot dashboard showing an interactive bioprocess plot" | `landing/src/app/layout.tsx:31-38` |

App-side copy is much barer: `app/layout.tsx:20-21` sets `title: 'fermPlot'`, `description: 'fermPlot'` — the app has **no meta description**, and no title template, so every route's browser tab reads just "fermPlot".

The app does carry one piece of product voice worth preserving — the onboarding promise in `lib/onboarding.ts:7-11`, shared between the runs empty state and the help dialog:

1. "Upload a CSV export from your bioreactor"
2. "Review detected variables and mappings"
3. "Plot, compare and analyze"

### C.4 Semantic colour: what exists and what is missing

The token layer defines exactly **one** semantic colour: `--destructive`. There is **no `--success`, no `--warning`, no `--info`** token. Everything that needs those meanings reaches for raw Tailwind palette literals instead — see §I.2.

Semantic slots as they stand:

| Meaning | Token? | What is actually used |
|---|---|---|
| Error / destructive | ✅ `--destructive` | `bg-destructive`, `text-destructive`, `variant="destructive"` on Button/Badge |
| Success | ❌ | `text-green-*` / `bg-green-*` literals (see §I.2) |
| Warning | ❌ | `text-amber-*` / `text-yellow-*` literals |
| Info | ❌ | `text-blue-*` literals, or falls back to `muted-foreground` |
| Neutral / secondary | ✅ `--muted`, `--secondary` | |
| Focus | ✅ `--ring` | `focus-visible:ring-ring/50 ring-[3px]` — a consistent 3px ring everywhere |
| Invalid input | ✅ (derived) | `aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive` — applied consistently on Button, Badge, Input |

### C.5 Dark mode — status: **wired, styled, and toggleable; but not honoured by the data-viz layer**

**Provider.** `next-themes` 0.4.6. `app/layout.tsx:33-40`:

```tsx
<html lang="en" suppressHydrationWarning>
  <body ...>
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
```

`components/theme-provider.tsx` is a 10-line pass-through to `next-themes`. The dark variant is declared as `@custom-variant dark (&:is(.dark *))` (globals.css:7) — i.e. **class-based**, `.dark` on `<html>`.

**Toggles — there are two.**

1. **`ThemeToggleButton`** (`components/theme-toggle.tsx:83-114`) — a `variant="ghost" size="icon"` button in the top-right of the `SiteHeader` (`site-header.tsx:79`). It **cycles three states**: `system → light → dark → system` (`THEME_CYCLE`, theme-toggle.tsx:65). The icon reads `resolvedTheme` (what is actually on screen: `IconSun`/`IconMoon`) except in system mode where it shows `IconDeviceDesktop`. `aria-label` is a full sentence: `Theme: {current}. Switch to {upcoming}`.
2. **`ThemeToggle`** (`components/theme-toggle.tsx:16-62`) — an explicit 3-up `ToggleGroup` (Light / Dark / System, each a stacked 16px icon + `text-xs` label, `p-3`, `data-[state=on]:bg-accent`), rendered inside the **Settings modal** (`components/modals/settings-modal.tsx`, opened from the sidebar or by the sidebar's "Settings" item).

Both guard on a `useMounted()` hook to avoid hydration mismatch; `ThemeToggle` returns `null` before mount, `ThemeToggleButton` renders the desktop icon.

**Is dark mode actually styled?** Yes, broadly:
- Full `.dark` token block (globals.css:84-116) covering every surface, sidebar, and chart token.
- Component-level dark overrides are present throughout the shadcn primitives — e.g. `Button` outline: `dark:bg-input/30 dark:border-input dark:hover:bg-input/50` (`ui/button.tsx:16`); `Button` destructive: `dark:bg-destructive/60` (`:14`); `Input`: `dark:bg-input/30` (`ui/input.tsx:11`); `TabsTrigger`: `dark:data-[state=active]:bg-input/30 dark:data-[state=active]:border-input` (`ui/tabs.tsx:36`).
- Sonner toasts are theme-bound and token-bound (`ui/sonner.tsx:7, 10, 15-17`): `theme={theme}` plus `--normal-bg: var(--popover)`, `--normal-text: var(--popover-foreground)`, `--normal-border: var(--border)`.
- 15+ ad-hoc `dark:` pairs on hand-coloured elements, e.g. `features/upload/components/file-upload.tsx:367` `text-green-800 dark:text-green-300`.

**Where dark mode breaks.** See §G.8 — the ECharts option builders and AG Grid theme do not read `resolvedTheme`, so chart axes, labels, tooltips, grid lines and the grid chrome are styled for a light ground and are wrong on a dark page. This is the most visible dark-mode defect in the product, and it lands on the two surfaces users spend the most time in (run detail, Compare).

---

## D. Component inventory

Counts: **22** files in `components/ui/` (shadcn primitives) + **28** app-level components in `components/` + **~95** feature components under `features/`. Total non-test `.ts`/`.tsx` in `src`: 253 files, 19,770 lines.

### D.1 `frontend/src/components/ui/` — shadcn primitives (22 files)

| File | Lines | Exports | Purpose |
|---|---|---|---|
| `avatar.tsx` | 41 | `Avatar`, `AvatarImage`, `AvatarFallback` | Radix avatar; used only for the user identity chip in the sidebar footer |
| `badge.tsx` | 39 | `Badge`, `badgeVariants` | **cva**, 4 variants (`default`/`secondary`/`destructive`/`outline`), `asChild` |
| `breadcrumb.tsx` | 103 | Breadcrumb, List, Item, Link, Page, Separator, Ellipsis | in-page breadcrumbs (run detail); uses **lucide** `ChevronRight`, `MoreHorizontal` |
| `button.tsx` | 56 | `Button`, `buttonVariants` | **cva**, 6 variants × 4 sizes, `asChild` |
| `card.tsx` | 75 | `Card`, `CardHeader`, `CardFooter`, `CardTitle`, `CardAction`, `CardDescription`, `CardContent` | the app's main container; `@container/card-header` grid |
| `checkbox.tsx` | 29 | `Checkbox` | Radix; **lucide** `CheckIcon` |
| `collapsible.tsx` | 11 | `Collapsible`, `CollapsibleTrigger`, `CollapsibleContent` | thin Radix re-export; drives the Analytics nav disclosure |
| `dialog.tsx` | 125 | Dialog, Trigger, Portal, Close, Overlay, Content, Header, Footer, Title, Description | the **only** modal container in the app (12 call sites); **lucide** `XIcon` |
| `dropdown-menu.tsx` | 228 | 15 parts incl. `RadioGroup`, `RadioItem`, `CheckboxItem`, `SubTrigger` | user/workspace menu, run actions menu; **lucide** ×3 |
| `input.tsx` | 21 | `Input` | `h-9`, `rounded-md`, `shadow-xs`, `text-base md:text-sm` |
| `label.tsx` | 21 | `Label` | Radix label |
| `select.tsx` | 170 | Select, Group, Value, Trigger, Content, Label, Item, Separator, ScrollUp/DownButton | filters, metric pickers; **lucide** ×3 |
| `separator.tsx` | 28 | `Separator` | Radix |
| `sheet.tsx` | 127 | Sheet, Trigger, Close, Content, Header, Footer, Title, Description | side drawer — used in only **2** places (mobile sidebar, plot builder) |
| `sidebar.tsx` | **672** | 23 exports: `SidebarProvider`, `Sidebar`, `SidebarTrigger`, `SidebarRail`, `SidebarInset`, `SidebarInput`, `SidebarHeader/Footer/Content/Separator`, `SidebarGroup{,Label,Action,Content}`, `SidebarMenu{,Item,Button,Action,Badge,Skeleton,Sub,SubItem,SubButton}`, `useSidebar` | the whole shell system; **the largest single file in `components/`** |
| `skeleton.tsx` | 13 | `Skeleton` | `bg-accent animate-pulse rounded-md` |
| `sonner.tsx` | 25 | `Toaster` | theme-aware toast host, token-bound CSS vars |
| `table.tsx` | 90 | `Table`, `TableHeader/Body/Footer/Head/Row/Cell/Caption` | plain HTML table; 9 call sites (§I.5) |
| `tabs.tsx` | 54 | `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent` | run-detail tab bar; `h-9`, `bg-muted`, `rounded-lg`, `p-[3px]` |
| `toggle-group.tsx` | 68 | `ToggleGroup`, `ToggleGroupItem` | theme picker in Settings |
| `toggle.tsx` | 46 | `Toggle`, `toggleVariants` | **cva**, base for toggle-group |
| `tooltip.tsx` | 57 | `Tooltip`, `TooltipTrigger`, `TooltipContent`, `TooltipProvider` | collapsed-sidebar tooltips |

**shadcn primitives NOT installed** (a redesign will likely need several): `accordion`, `alert`, `alert-dialog`, `calendar`, `command`, `context-menu`, `data-table`, `date-picker`, `drawer` (vaul), `form` (react-hook-form), `hover-card`, `menubar`, `navigation-menu`, `pagination`, `popover`, `progress`, `radio-group`, `resizable`, `scroll-area`, `slider`, `switch`, `textarea`, `chart` (shadcn's Recharts wrapper).

Notably absent and felt: **`alert`** (every inline warning is hand-rolled), **`alert-dialog`** (destructive confirmations use plain `Dialog`), **`command`** (the 426-line search palette is hand-built on `Dialog`), **`popover`**, **`progress`** (upload progress is hand-rolled), **`switch`**, **`textarea`**, **`form`**.

### D.2 `cva` (class-variance-authority) variants — only 4 in the codebase

| Component | file:line | Variants |
|---|---|---|
| `buttonVariants` | `ui/button.tsx:7-33` | variant: `default` · `destructive` · `outline` · `secondary` · `ghost` · `link`  ·  size: `default` (h-9 px-4) · `sm` (h-8 px-3) · `lg` (h-10 px-6) · `icon` (size-9) |
| `badgeVariants` | `ui/badge.tsx:7-24` | variant: `default` · `secondary` · `destructive` · `outline`  (no size axis) |
| `sidebarMenuButtonVariants` | `ui/sidebar.tsx:435-...` | variant: `default` · `outline`  ·  size: `default` (h-8 text-sm) · `sm` (h-7 text-xs) · `lg` (h-12 text-sm) |
| `toggleVariants` | `ui/toggle.tsx:9-...` | variant: `default` · `outline`  ·  size: `default` · `sm` · `lg` |

**No custom variants have been added to any of them.** In particular `Badge` has only the four stock variants, which is why every status colour in the product is applied as a `className` string override rather than a variant — see §G.13 and §I.3.

Full `Button` base class (`button.tsx:8`), which fixes the interaction language app-wide:
```
inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium
transition-all disabled:pointer-events-none disabled:opacity-50
[&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0
outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]
aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive
```
Key derived rules: **icons default to 16px** inside buttons; **focus ring is 3px at 50% `--ring`**; disabled is 50% opacity, not a colour change.

### D.3 `frontend/src/components/` — app-level components (28 files, grouped)

**Shell & chrome**

| File | Lines | Purpose |
|---|---|---|
| `workspace-app-shell.tsx` | 98 | The dashboard shell: `SidebarProvider` → `KeyboardShortcutsProvider` → `BreadcrumbTitleProvider` → `AppSidebar` + `SidebarInset`(`SiteHeader` + content) + the 4 global modals. Also owns the 4 workspace status screens (loading / switching / identity-error / not-signed-in / choose-a-workspace). |
| `app-sidebar.tsx` | 221 | Sidebar composition: header (logo + wordmark), `NavMain`, `NavData`, secondary items, `NavUser` footer. Owns the nav data structure. |
| `site-header.tsx` | 83 | Top bar: `SidebarTrigger`, vertical separator, pathname-derived page title, search trigger button with `⌘K` chip, theme toggle. Exports `pageTitleFromPathname()`. |
| `nav-main.tsx` | 95 | Primary nav group; supports one level of `Collapsible` sub-items and a numeric badge (capped at `99+`). |
| `nav-data.tsx` | 38 | The "Data" nav group with a `SidebarGroupLabel`; hidden when the sidebar is icon-collapsed. |
| `nav-user.tsx` | 284 | User identity chip + dropdown: avatar initials, name, email, workspace label, **workspace switcher** (`DropdownMenuRadioGroup`), platform-role display, dev-persona switcher, Sign out. Handles loading / error / signed-out states inline. |
| `page-container.tsx` | 34 | The single page gutter (§A.6). |
| `breadcrumb-title-provider.tsx` | 78 | Lets a page publish a human label for its opaque-id URL segment (run name on `/runs/<uuid>`), consumed by `SiteHeader`. |
| `theme-provider.tsx` | 10 | `next-themes` pass-through. |
| `theme-toggle.tsx` | 115 | `ThemeToggle` (3-up group, in Settings) + `ThemeToggleButton` (header cycle). |
| `query-provider.tsx` | 10 | TanStack Query client provider. |
| `keyboard-shortcuts-provider.tsx` | 121 | Global shortcut dispatch + the single modal registry (`openModal(id)`), so two modal layers cannot co-exist. |
| `coming-soon.tsx` | 45 | The placeholder surface: circular `bg-muted p-6` icon badge (48px icon), `text-2xl` title, `max-w-md` description, a "Coming Soon" clock row, optional outline CTA. |
| `table-pagination.tsx` | 65 | Prev/next offset pager for server-paged tables. |
| `error-boundary.tsx` | 82 | Generic React error boundary (lucide `AlertCircle`). |
| `feature-error-boundary.tsx` | 98 | Per-feature boundary with retry + "go home" (lucide `AlertTriangle`, `Home`, `RefreshCw`). |

**Modals (`components/modals/`, 4 files)** — all built on `ui/dialog`, all registered through `KeyboardShortcutsProvider`:

| File | Lines | Purpose |
|---|---|---|
| `search-modal.tsx` | **426** | The command palette (`⌘K`): searches runs, offers facet deep-links into `/runs?<facet>=`. Hand-built — there is no shadcn `command` primitive installed. |
| `help-modal.tsx` | 111 | Help / onboarding steps (shares `ONBOARDING_STEPS` with the runs empty state). |
| `keyboard-shortcuts-modal.tsx` | 79 | Shortcut cheat sheet (`?` / `/`), `<kbd>` chips grouped by category. |
| `settings-modal.tsx` | 35 | Settings; today it contains only the `ThemeToggle`. |

**Dashboard widgets (`components/dashboard/`, 6 files)**

| File | Lines | Purpose |
|---|---|---|
| `widget-registry.tsx` | 57 | `WIDGET_REGISTRY` + `DEFAULT_LAYOUT`. Widget ids: `stats` · `usage_chart` · `recent_activity` · `quick_actions`. Col spans: `col-span-full` / `lg:col-span-4` / `lg:col-span-3` / `lg:col-span-2`. `UsageChart` is `next/dynamic` `ssr:false` with a measured `h-[478px]` skeleton (ECharts was 188 kB of first load). |
| `stats-cards.tsx` | 110 | KPI tile row ("Key Metrics"). |
| `usage-chart.tsx` | 194 | "System Usage" ECharts widget. |
| `recent-activity.tsx` | 148 | "Recent Activity" feed. |
| `quick-actions.tsx` | 38 | 3 tall (`h-20 flex-col`) outline buttons: Upload Data · Runs · Analytics, with 24px icons. |
| `sortable-widget.tsx` | 56 | `@dnd-kit` drag wrapper — the dashboard is **user-rearrangeable** (layout persisted via `hooks/use-dashboard-layout.ts`). |

**Charts (`components/charts/`, 6 non-test files)** — see §G.

### D.4 Icon libraries — both installed, 74/26 split

| Library | Version | Files importing (non-test) | Distinct icons used |
|---|---|---|---|
| **`@tabler/icons-react`** | ^3.31.0 | **42** | **51** |
| **`lucide-react`** | ^0.509.0 | **15** | **15** |

`components.json` declares `"iconLibrary": "lucide"` — so every future `npx shadcn add` will pull lucide, while 74% of the app is Tabler.

The split is almost perfectly clean along one line: **lucide is used only inside `components/ui/` (the vendored shadcn primitives) and inside error boundaries; Tabler is used everywhere product code was hand-written.** The exceptions — genuine mixing in feature code — are 4 files:

- `features/runs/components/assays-tab.tsx:3` — `ArrowDown`, `ArrowUp`
- `features/runs/components/curation-panel.tsx:3` — `RotateCcw`, `Save`, `ShieldAlert`
- `features/runs/components/mapping-review-panel.tsx:3` — `CheckCircle2`, `RefreshCw`
- `features/runs/components/assay-entry-form.tsx:3` — `Save`

…and the two error routes `app/error.tsx:3` (`AlertCircle`, `RefreshCw`) and `app/(dashboard)/analytics/error.tsx:3` (`AlertCircle`, `ArrowLeft`, `RefreshCw`).

**Duplicate concepts across the two sets** (the same idea drawn twice, in two styles, sometimes on the same screen): refresh (`IconRefresh` / `RefreshCw` / `IconRotateClockwise` / `RotateCcw`), check (`IconCheck`, `IconCircleCheck` / `CheckIcon`, `CheckCircle2`), chevrons (`IconChevronRight/Left/Down` / `ChevronRight`, `ChevronDownIcon`, `ChevronUpIcon`), close (`IconX` / `XIcon`), alert (`IconAlertCircle` / `AlertCircle`, `AlertTriangle`), home (`IconHome` / `Home`), arrows (`IconArrowLeft` / `ArrowLeft`, `ArrowUp`, `ArrowDown`).

**Full Tabler icon set in use (51):** `IconAlertCircle` `IconArchive` `IconArrowLeft` `IconArrowsJoin` `IconBook` `IconChartBar` `IconChartLine` `IconCheck` `IconChevronDown` `IconChevronLeft` `IconChevronRight` `IconCircleCheck` `IconClock` `IconCopy` `IconDatabase` `IconDatabaseOff` `IconDeviceDesktop` `IconDots` `IconDotsVertical` `IconDownload` `IconEdit` `IconExternalLink` `IconFilter` `IconFilterOff` `IconFlask2` `IconFolder` `IconGitCompare` `IconGripVertical` `IconHelp` `IconHistory` `IconHome` `IconKeyboard` `IconLayoutDashboard` `IconLayoutGrid` `IconLogin2` `IconLogout` `IconMoon` `IconPlus` `IconRefresh` `IconReport` `IconRotateClockwise` `IconRoute2` `IconRulerMeasure` `IconSearch` `IconSettings` `IconSun` `IconTrash` `IconUpload` `IconUserPlus` `IconUsers` `IconX`

**Full lucide set in use (15):** `AlertCircle` `AlertTriangle` `ArrowDown` `ArrowLeft` `ArrowUp` `CheckCircle2` `CheckIcon` `ChevronDownIcon` `ChevronRight` `ChevronUpIcon` `CircleIcon` `Home` `MoreHorizontal` `PanelLeftIcon` `RefreshCw` `RotateCcw` `Save` `ShieldAlert` `XIcon`

Default icon size is **16px** (`size-4`), enforced by `[&_svg:not([class*='size-'])]:size-4` in `buttonVariants` and `[&>svg]:size-4` in `sidebarMenuButtonVariants`. Badges force 12px (`[&>svg]:size-3`). Exceptions: 24px in `quick-actions.tsx:30` and `access-requests-view.tsx:127`, 48px in `coming-soon.tsx:25`.

### D.5 Duplicated / near-duplicate components

| Duplication | Files | Note |
|---|---|---|
| **Four identical `ComingSoon` wrappers** | `features/equipment/equipment-view.tsx` (18L) · `features/projects/projects-view.tsx` (18L) · `features/reports/reports-view.tsx` (18L) · `features/team/team-view.tsx` (14L) | Byte-for-byte the same shape; only title/description/icon/link differ. Could be data. |
| **Two theme toggles** | `theme-toggle.tsx` `ThemeToggle` + `ThemeToggleButton` | Deliberate (header cycle vs Settings picker) but they encode the same state twice. |
| **Two breadcrumb systems** | `ui/breadcrumb.tsx` (in-page, run detail) + `site-header.tsx` `pageTitleFromPathname` + `breadcrumb-title-provider.tsx` (header trail) | Two independent derivations of "where am I", which must be kept in sync by hand — `site-header.tsx:29-31` explicitly documents having to match sidebar labels ("Access Requests"). |
| **Four+ empty-state components, no shared primitive** | `features/runs/components/runs-empty-state.tsx` (71L) · `features/runs/components/run-data-empty-state.tsx` (50L) · `features/data-library/components/metrics-empty-state.tsx` (36L) · `features/comparison/components/comparison-empty-result.tsx` (62L) · `components/coming-soon.tsx` (45L) | Same visual idea (centred icon + title + description + CTA), five hand-built implementations. |
| **Three+ skeleton components, no shared primitive** | `features/runs/components/runs-skeleton.tsx` (45L) · `features/data-library/components/metrics-skeleton.tsx` (24L) · `features/upload/upload-view-skeleton.tsx` (18L) | Each mirrors one page's layout by hand. |
| **Two error boundaries** | `components/error-boundary.tsx` (82L) + `components/feature-error-boundary.tsx` (98L) | Overlapping responsibilities; only the feature one is wired into the shell. |
| **Two tabular systems** | AG Grid (3 files) vs `ui/table` (9 files) | See §I.5. |

---

## E. Layout shell

### E.1 Route groups

```
app/
├── layout.tsx                  root: <html>/<body>, fonts, ThemeProvider, QueryProvider, AuthProvider, <Toaster/>
├── (auth)/layout.tsx           centred single column, no sidebar, no workspace context
└── (dashboard)/layout.tsx      → <WorkspaceAppShell>  (sidebar + header)
```

### E.2 Root layout — `app/layout.tsx` (55 lines)

Provider order (outermost first): `ThemeProvider` → `QueryProvider` → `AuthProvider` → `{children}` + `<Toaster />`. The `Toaster` is deliberately a **sibling of the shell, not a child** (comment at `:44-47`) so no shell early-return state can unmount an in-flight toast — e.g. the 403 explanation from `use-run-analysis`.

Metadata: `title: 'fermPlot'`, `description: 'fermPlot'`, `icons.icon: '/fermplot_logo.png'` (`:19-25`).

### E.3 Auth layout — `app/(auth)/layout.tsx` (28 lines) — VERBATIM structure

```tsx
<div className="bg-muted/40 flex min-h-svh flex-col items-center justify-center px-4 py-10">
  <div className="flex w-full max-w-sm flex-col gap-6">
    <Link href="/login" className="flex items-center justify-center gap-2 self-center font-semibold">
      <Image src="/fermplot_logo.png" width={28} height={28} alt="" className="size-7" />
      <span className="text-lg">fermPlot</span>
    </Link>
    {children}
  </div>
</div>
```

- Ground: `bg-muted/40` (light `#F5F5F5` @ 40% over white → ≈ `#FAFAFA`); full `min-h-svh`, vertically + horizontally centred.
- Column width: **`max-w-sm` = 384px** — the only max-width constraint in the app.
- Gutter: `px-4 py-10`; internal stack gap `gap-6` (24px).
- Lock-up: 28px logo + `text-lg font-semibold` "fermPlot" wordmark, centred, linking to `/login`.
- Each auth page then renders a `Card` beneath it. No sidebar, no header, no theme toggle, no workspace anything.

### E.4 Dashboard shell — `app/(dashboard)/layout.tsx` → `components/workspace-app-shell.tsx`

```
SidebarProvider                      (ui/sidebar.tsx — owns open/collapsed state, cookie-persisted)
└── KeyboardShortcutsProvider        (global ⌘-shortcuts + the single modal registry)
    └── BreadcrumbTitleProvider      (page-published label for the deepest crumb)
        ├── AppSidebar variant="inset"
        └── SidebarInset  (<main>)
            ├── SiteHeader
            └── FeatureErrorBoundary key={scopeKey} featureName="Application"
                └── <div className="flex min-h-0 flex-1 flex-col">{content}</div>
    ── KeyboardShortcutsModal · SearchModal · HelpModal · SettingsModal   (siblings of the shell)
```

`min-h-0` on the content box is deliberate (comment at `workspace-app-shell.tsx:83-85`): it lets a page such as the runs table own the viewport, scroll its own body, and pin its pagination.

**Five shell-level status screens** (`workspace-app-shell.tsx:16-74`) replace page content entirely. Each is a centred `min-h-[50vh]`, `max-w-md`, `text-center` block with a `text-base font-medium` title, a `text-muted-foreground text-sm` description, and an optional `variant="outline"` **Retry** button:

| State | Title | Description |
|---|---|---|
| loading | "Loading your workspace…" | "Preparing an isolated view of your fermPlot data." |
| switching | "Switching workspace…" | same |
| identity error | "Identity unavailable" | "fermPlot could not verify your current profile. Check your connection and try again." + Retry |
| not authenticated | "Not signed in" | "An authenticated profile is required to view workspace data." |
| no workspace | "Choose a workspace" | "Select one from your profile menu before opening workspace data." |

### E.5 Sidebar — `components/app-sidebar.tsx` (221 lines)

`<Sidebar collapsible="offcanvas" variant="inset">`. Geometry from `ui/sidebar.tsx:25-27`:

| Constant | Value |
|---|---|
| `SIDEBAR_WIDTH` | **`16rem` = 256px** |
| `SIDEBAR_WIDTH_MOBILE` | **`18rem` = 288px** (rendered as a `Sheet`) |
| `SIDEBAR_WIDTH_ICON` | **`3rem` = 48px** |
| Cookie | `sidebar_state`, max-age 7 days |
| Collapse toggle | `SidebarTrigger` in the header (lucide `PanelLeftIcon`) **and** `⌘B` (`lib/keyboard-shortcuts/config.ts:50-56`) **and** the `SidebarRail` drag edge |

**Header (`:187-204`):** a `SidebarMenuButton` with `!p-1.5`, linking to `/`, containing the 20×20 logo (`!size-5`) + `<span className="text-base font-semibold">fermPlot</span>`.

**Nav group 1 — `NavMain` (no group label), in order (`:66-114`):**

| # | Label | Route | Icon (Tabler) | Notes |
|---|---|---|---|---|
| 1 | Dashboard | `/` | `IconLayoutDashboard` | |
| 2 | Runs | `/runs` | `IconRoute2` | flattened from a group; the comment at `:72-74` records why |
| 3 | Analytics | `/analytics` | `IconChartBar` | **collapsible**, `IconChevronRight` rotates 90° on open |
| 3a | ↳ Overview | `/analytics` | — | sub-item, no icon |
| 3b | ↳ Compare | `/analytics/compare` | — | sub-item, no icon |
| 4 | Projects | `/projects` | `IconFolder` | **flag-gated** `NEXT_PUBLIC_SHOW_PLANNED_SURFACES` |
| 5 | Equipment | `/equipment` | `IconFlask2` | flag-gated |
| 6 | Team | `/team` | `IconUsers` | flag-gated |
| 7 | Access Requests | `/admin/access-requests` | `IconUserPlus` | **platform-admin only**, carries a numeric badge of pending requests, capped `99+` (`nav-main.tsx:29-33`) |

**Nav group 2 — `NavData`, `SidebarGroupLabel` = "Data" (`nav-data.tsx:23`), hidden when icon-collapsed (`:22`). Order (`app-sidebar.tsx:132-159`):**

| # | Label | Route | Icon |
|---|---|---|---|
| 1 | Upload | `/upload` | `IconUpload` |
| 2 | Data Library | `/data-library` | `IconDatabase` |
| 3 | Metrics | `/data-library/metrics` | `IconRulerMeasure` |
| 4 | Reports | `/reports` | `IconReport` — flag-gated |

**Nav group 3 — secondary, pushed to the bottom with `mt-auto` (`app-sidebar.tsx:208-215`). These are buttons that open modals, not links (`:115-131`):**

| Label | Icon | Opens |
|---|---|---|
| Settings | `IconSettings` | Settings modal |
| Get Help | `IconHelp` | Help modal |
| Search | `IconSearch` | Search palette (also `⌘K`) |

> Order oddity: **Search is listed last**, below Settings and Get Help, despite being the most-used of the three and also having a dedicated header button.

**Footer — `NavUser` (`nav-user.tsx`).** A `size="lg"` `SidebarMenuButton` (`h-auto min-h-12`) containing:
- 32px `Avatar` (`size-8 rounded-lg`) with an initials `AvatarFallback` (`bg-sidebar-primary text-sidebar-primary-foreground text-xs font-semibold`); initials are the first letters of up to two name words, fallback `"FP"` (`:27-35`).
- A three-line stack: `display_name` (`text-sm font-medium`), `email` (`text-xs text-muted-foreground`), workspace label (`text-xs text-muted-foreground`) — all `truncate`.
- `IconDotsVertical` trailing.

**The workspace switcher lives inside this dropdown** (`nav-user.tsx:166-279`), not as a separate top-of-sidebar control. `DropdownMenuContent` is `side={isMobile ? 'top' : 'right'}`, `align="start"`, `sideOffset={4}`, `collisionPadding={12}`, `max-h-(--radix-dropdown-menu-content-available-height) w-(--radix-dropdown-menu-trigger-width) min-w-56 overflow-y-auto rounded-lg`. Contents in order:

1. Identity block (avatar + name + email).
2. Separator → **"WORKSPACE"** eyebrow (`text-[11px] font-medium uppercase tracking-wide text-muted-foreground`), the active workspace name, and its role (`text-xs capitalize`).
3. Separator → **"PLATFORM ROLE"** eyebrow + roles, only if `platform_roles.length > 0`.
4. Separator → **"Switch workspace"** label + a `DropdownMenuRadioGroup` of every workspace (name + `capitalize` role), only shown when the user belongs to **more than one** workspace.
5. Separator → **"Development profile"** radio group (dev personas), only in dev.
6. Separator → **Sign out** (`IconLogout`), only when cookie-session auth is on.

Empty/fallback workspace labels: `"Choose a workspace"` when context is required, `"No workspace access"` otherwise (`:132-134`).

### E.6 Top bar — `components/site-header.tsx` (83 lines)

```tsx
<header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear
                   group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
  <div className="flex w-full min-w-0 items-center gap-1 px-4 py-2 lg:gap-2 lg:px-6 2xl:px-8">
```

Left → right: `SidebarTrigger` (`-ml-1`) · vertical `Separator` (`mx-2`, `h-4`) · **page title** (`min-w-0 truncate font-semibold`) · flexible spacer · **Search button** (`variant="outline" size="sm"`, `text-muted-foreground font-normal`, `IconSearch` + "Search…" hidden below `sm` + a `<kbd>` chip showing `⌘K`/`Ctrl K`) · **`ThemeToggleButton`** (ghost icon).

> **Bug worth fixing in the redesign:** `--header-height` is **never defined** — `grep -rn "header-height" src/` returns only these two usages in `site-header.tsx:59`. The header's height is therefore whatever its `py-2` padding + content produces (~52px), and the `transition-[width,height]` and the collapsed-state height rule are both inert.

**Breadcrumbs** are not a `Breadcrumb` component in the header — the title is a `/`-joined string built by `pageTitleFromPathname(pathname, resolvedIdLabel)` (`site-header.tsx:33-50`):
- splits the pathname, **drops UUID and numeric segments**,
- title-cases each remaining segment word-by-word (`data-library` → "Data Library"),
- joins with `" / "`,
- appends a page-published human label when an id segment was dropped (so `/runs/<uuid>` reads `Runs / My Run Name`),
- returns `"Dashboard"` for `/`.

The docblock (`:15-32`) records that sidebar labels are written to match this function's output, so "Access Requests" is title-cased in both places. Genuine `ui/breadcrumb` components are used only *inside* the run-detail page.

### E.7 Content area & responsive behaviour

`SidebarInset` (`ui/sidebar.tsx:111-125`) is `<main className="bg-background relative flex w-full flex-1 flex-col">` plus, for `variant="inset"`:

| Breakpoint | Behaviour |
|---|---|
| `< md` (768px) | Sidebar becomes an off-canvas `Sheet` (288px wide). Inset gets **no** margin or rounding — content is edge-to-edge. |
| `md` (768px+) | `m-2 ml-0 rounded-xl shadow-sm`; when collapsed, `ml-2`. The wrapper is `bg-sidebar`, so the inset reads as a raised white card floating on the sidebar tint. |
| `xl` (1280px+) | Margin tightens to `m-1`. |
| `2xl` (1536px+) | `m-0 rounded-none shadow-none` — "Reduce outer gutters/rounding on larger screens for more canvas" (comment `:118`). The card metaphor disappears at large sizes. |

Page gutter on top of that: `px-4` → `lg:px-6` → `2xl:px-8`, `py-6`. **No content max-width at any size.**

### E.8 Keyboard shortcuts (`lib/keyboard-shortcuts/config.ts`)

| Key | Category | Action |
|---|---|---|
| `D` | navigation | Go to Dashboard (`/`) |
| `R` | navigation | Go to Runs (`/runs`) |
| `U` | navigation | Go to Upload (`/upload`) |
| `G` | navigation | Go to Analytics (`/analytics`) — "G for graphs"; A/C avoided because the handler `preventDefault`s and would steal select-all/copy (`config.ts:31-34`) |
| `Y` | navigation | Go to Compare (`/analytics/compare`) |
| `B` | actions | Toggle sidebar |
| `K` | modals | Open search |
| `/` | modals | Show keyboard shortcuts |

---

## F. Route & surface inventory

**26 page-bearing files, 1,992 lines** in `app/` — but the weight is in `features/` (12,520 non-test LOC).

### F.0 Route map

| Route | File | LOC |
|---|---|---|
| `/login` | `app/(auth)/login/page.tsx` | 16 |
| `/forgot-password` | `app/(auth)/forgot-password/page.tsx` | 10 |
| `/reset-password` | `app/(auth)/reset-password/page.tsx` | 16 |
| `/request-access` | `app/(auth)/request-access/page.tsx` | 10 |
| `/invite/accept` | `app/(auth)/invite/accept/page.tsx` | 16 |
| `/` | `app/(dashboard)/page.tsx` | 115 |
| `/runs` | `app/(dashboard)/runs/page.tsx` | 5 |
| `/runs/[id]` | `app/(dashboard)/runs/[id]/page.tsx` | **705** |
| `/analytics` | `app/(dashboard)/analytics/page.tsx` | 21 |
| `/analytics/compare` | `app/(dashboard)/analytics/compare/page.tsx` | 13 |
| `/data-library` | `app/(dashboard)/data-library/page.tsx` | 5 |
| `/data-library/metrics` | `app/(dashboard)/data-library/metrics/page.tsx` | 5 |
| `/equipment` | `app/(dashboard)/equipment/page.tsx` | 5 |
| `/projects` | `app/(dashboard)/projects/page.tsx` | 5 |
| `/reports` | `app/(dashboard)/reports/page.tsx` | 5 |
| `/team` | `app/(dashboard)/team/page.tsx` | 5 |
| `/upload` | `app/(dashboard)/upload/page.tsx` | 11 |
| `/admin/access-requests` | `app/(dashboard)/admin/access-requests/page.tsx` | 5 |
| — | `app/error.tsx`, `app/global-error.tsx`, `app/not-found.tsx`, `app/(dashboard)/analytics/error.tsx` | |

> **Feature-flag debt:** Projects, Equipment, Team (`app-sidebar.tsx:95-113`) and Reports (`:150-158`) appear in the nav only when `NEXT_PUBLIC_SHOW_PLANNED_SURFACES === 'true'` (`lib/feature-flags.ts:2`). Their routes always exist and always render "Coming Soon".

### F.1 `(auth)/login` — `app/(auth)/login/page.tsx:9`

1. **Purpose** — Sign in; redirects an already-authenticated visitor to `safeNextPath(?next)`.
2. **Components** — `<Suspense fallback={null}>` → `LoginForm` (`features/auth/components/login-form.tsx`, 134 LOC). Card layout.
3. **Data** — Header "Sign in" / "Use the email and password for your fermPlot account." (`:75-76`). Fields: **Email** (`:81`, `autoComplete="username"`), **Password** (`:95`) with inline **Forgot password?** → `/forgot-password`. No placeholders on any field.
4. **Actions** — Submit **Sign in** / **Signing in…** (`:122`); footer "No account yet? **Request access**" → `/request-access` (`:124-129`).
5. **States** — Loading: **MISSING as a skeleton** — Suspense fallback is literally `null` (`page.tsx:12`), so the form pops in. Error: PRESENT, `role="alert"` paragraph (`:114-118`) with mapped copy (`:22-37`): "Email or password is incorrect." (401), "Too many sign-in attempts. Wait a minute and try again." (429), "Sign-in is not available right now. Try again in a moment." (503), "Enter a valid email address.", fallback "Something went wrong. Try again."
6. **Modals** — none.
7. **Real surface.**

### F.2 `(auth)/forgot-password` — `app/(auth)/forgot-password/page.tsx:8`

1. **Purpose** — Request a password-reset link with a uniform (non-enumerating) acknowledgement.
2. **Components** — `ForgotPasswordForm` (116 LOC). No Suspense wrapper.
3. **Data** — Two card states. Submitted: "Check your email" / "If an account exists for that address, a reset link is on its way. It expires in an hour." (`:21-22`). Default: "Forgot your password?" / "Enter the email for your fermPlot account and we'll send a link to choose a new one." (`:75-78`). One field: **Email**, `maxLength={255}`.
4. **Actions** — **Send reset link** / **Sending…** (`:104`); **Back to sign in** (`:65`, `:106-111`).
5. **States** — Loading: label swap only, **no skeleton**. Error: PRESENT (`:23-33`) — "Enter a valid email address.", "Too many attempts from this connection. Wait a minute and try again." (429), "Password reset is not available right now. Try again in a moment." (503).
6. **Modals** — none. 7. **Real surface.**

### F.3 `(auth)/reset-password` — `app/(auth)/reset-password/page.tsx:9`

1. **Purpose** — Consume a `?token=`, set a new password, sign in.
2. **Components** — `<Suspense fallback={null}>` → `ResetPasswordForm` (44 LOC), a **copy-only wrapper** over the shared `SetPasswordForm` (`set-password-form.tsx`, 236 LOC, `idPrefix="reset"`).
3. **Data** — Four render states (`set-password-form.tsx:140-173`). Checking: "Checking your reset link…". Invalid: "Reset link not valid" / "This reset link is invalid, expired, or already used." Ready: `Choose a new password, {displayName}` / "Your old password stops working as soon as you set the new one." Fields: **Email** (readOnly, prefilled from token preview, `:182-190`), **Password** with helper "At least {MIN_PASSWORD_LENGTH} characters." (`:205-207`), **Confirm password** (`:210`).
4. **Actions** — **Set new password and sign in** / **Setting password…**; on success `router.replace('/runs')` (`:129`). Invalid-state: **Request a new link** → `/forgot-password`, **Back to sign in** → `/login`.
5. **States** — Checking: PRESENT as a card, but **no spinner and no skeleton** — just a title. Fourth state `unavailable`: "Could not check your link" / "fermPlot is not reachable right now. Try the link again shortly." — **retry button MISSING**. Validation errors PRESENT (`:118`, `:122`, `:55-61`).
6. **Modals** — none. 7. **Real surface.**

### F.4 `(auth)/request-access` — `app/(auth)/request-access/page.tsx:8`

1. **Purpose** — Closed-beta access request.
2. **Components** — `RequestAccessForm` (161 LOC). No Suspense.
3. **Data** — Submitted: "Thanks — request received" / "We'll email you at {email} when you're approved…" (`:59-68`). Default: "Request access" / "fermPlot is in a closed beta. Tell us who you are and we'll set up an account." (`:77-80`). Fields, none with placeholders: **Name** (`:85`), **Email** (`:98`), **Organization (optional)** (`:112`), **What do you want to test? (optional)** (`:126`) — a **raw `<textarea>`**, 3 rows, maxLength 2000.
4. **Actions** — **Request access** / **Sending…** (`:149`); footer "Already have an account? **Sign in**".
5. **States** — Error PRESENT (`:19-25`). Loading: label swap only.
6. **Modals** — none. 7. **Real surface.**

### F.5 `(auth)/invite/accept` — `app/(auth)/invite/accept/page.tsx:9`

1. **Purpose** — Accept an invite token and set the first password.
2. **Components** — `<Suspense fallback={null}>` → `AcceptInviteForm` (46 LOC) → the same `SetPasswordForm` with `idPrefix="invite"`.
3. **Data** — Copy (`accept-invite-form.tsx:8-17`): checking "Checking your invite…"; invalid "This invite no longer works" / "It may have expired, already been used, or belonged to an account removed during the beta. Choose the recovery path that matches your situation."; ready `Welcome, {displayName}` / "Choose a password to finish setting up your account."
4. **Actions** — **Set password and sign in** / **Setting password…**. Invalid-state: **Email me a new sign-in link**, **Request access again**, **Back to sign in**.
5. **States** — Same gaps as F.3: checking has no spinner; `unavailable` has no retry.
6. **Modals** — none. 7. **Real surface.**

### F.6 `(dashboard)/` — Dashboard home — `app/(dashboard)/page.tsx:28`

1. **Purpose** — Customizable widget board with drag-to-reorder and localStorage persistence.
2. **Components** — `DndContext` + `SortableContext` (`rectSortingStrategy`) over a `grid md:grid-cols-2 lg:grid-cols-7` (`:87`); each widget wrapped in `SortableWidget` → `FeatureErrorBoundary` (`minHeightClassName="min-h-[220px]"`, `:101-106`). Layout from `useDashboardLayout` (`hooks/use-dashboard-layout.ts:33`, key `dashboard-layout-v2`, reconciles unknown/duplicate ids).
3. **Data** — `<h2>` **"Dashboard"** (`:57`) — no `<h1>` on the page.
4. **Actions** — **Customize** ↔ **Done Editing** toggle (`:70-80`); **Reset Layout** (`:60-63`, only while editing); per-widget drag grip with `sr-only` "Drag widget" (`sortable-widget.tsx:49`).
5. **States** — Loading: `return <PageContainer>Loading dashboard…</PageContainer>` (`:51`) — **bare text, no skeleton**. Error: no page-level boundary of its own; each widget has one.
6. **Modals** — none page-level. 7. **Real surface.**

**Widget registry** — `components/dashboard/widget-registry.tsx:25`. `DEFAULT_LAYOUT = ['stats','usage_chart','recent_activity','quick_actions']` (`:52`).

| id | Component | registry `title` | `defaultColSpan` |
|---|---|---|---|
| `stats` | `StatsCards` | **Key Metrics** | `col-span-full` |
| `usage_chart` | `UsageChart` (dynamic, `ssr:false`, `Skeleton h-[478px]`) | **System Usage** | `col-span-full lg:col-span-4` |
| `recent_activity` | `RecentActivity` | **Recent Activity** | `col-span-full lg:col-span-3` |
| `quick_actions` | `QuickActions` | **Quick Actions** | `col-span-full lg:col-span-2` |

> The registry `title` values ("Key Metrics", "System Usage") are used **only** by the error boundary — the rendered cards say something different ("Activity, last 14 days", "Recent activity"). That drift will confuse a redesign.

**Widget contents:**
- **StatsCards** (`stats-cards.tsx:52`, 110 LOC) — 3 whole-card links, `md:grid-cols-3`. Tiles: **Runs in workspace** / "Every run you can see here" → `/runs`; **Completed runs** / "Runs that finished" → `/runs?status=completed`; **Ingestions, last 7 days** / "CSV uploads processed" → `/upload`. Value `toLocaleString()` else `'--'`. Loading: per-tile `Skeleton h-8 w-16`. Error: the whole grid collapses to ONE card "Workspace stats unavailable" + **Try again** (`:63-77`). Empty state MISSING (zero renders as "0").
- **UsageChart** (`usage-chart.tsx:158`, 194 LOC) — ECharts grouped bar. Title "Activity, last 14 days", description "Ingestion jobs and runs created per day, in UTC". Series/legend: **Runs** `#3b82f6`, **Ingestions** `#0d9f74`. X = `MMM DD` UTC categories, Y `minInterval: 1`. Loading `Skeleton h-[350px]`; error "The activity chart could not load." + **Try again**. **Empty state MISSING** — an idle workspace renders an all-zero chart.
- **RecentActivity** (`recent-activity.tsx:98`, 148 LOC) — merged feed, `MAX_ITEMS = 10`. Titles: "Run created", `Ingestion {status}`, `Analysis {status}`. Loading: 3× `Skeleton h-9`. Empty: "No activity yet — upload a CSV to get started" — **text only, no CTA button**. Error + **Try again**.
- **QuickActions** (`quick-actions.tsx:19`, 38 LOC) — static `h-20 flex-col` outline buttons: **Upload Data**, **Runs**, **Analytics**. No states.

### F.7 `(dashboard)/runs` — Run library — `app/(dashboard)/runs/page.tsx:3`

1. **Purpose** — The workspace run list: faceted discovery, grouping, multi-select, bulk compare/export/archive.
2. **Components** — `RunsView` (`features/runs/runs-view.tsx:424`, 434 LOC) → `PageContainer fill` → `RunsViewErrorBoundary` → `Suspense` → `RunsViewContent`. Children: `RunsFilters` (343), `SelectionToolbar` (144), `RunsTable` (388, **dynamic `ssr:false`** — ag-grid was 253 kB of first load, `:36`), `TablePagination`, `RunsEmptyState` (71), `RunsSkeleton`.
3. **Data** — Page size 50 (`:41`).

   **Runs list table columns** (`runs-table.tsx:151-272`), in order — a pinned-left 50px selection checkbox column (`:284`) then:

   | # | `headerName` | field | flex / minWidth | Rendering |
   |---|---|---|---|---|
   | 1 | **Name** | `name` | 2.5 / 140 | `<Link href={/runs/${id}} prefetch={false}>`; group rows render `GroupHeaderRenderer` |
   | 2 | **Status** | `status` | 1 / 100 | colored `Badge` |
   | 3 | **Start Time** | `startTime` | 1.5 / 130 | `YYYY-MM-DD HH:MM` (ISO slice) or `--` |
   | 4 | **End Time** | `endTime` | 1.5 / 130 | same |
   | 5 | **Duration** | `durationHours` | 1 / 100 | `formatDuration` — `<1h` 2dp, `<24h` 1dp, else `{d} d {h} h` |
   | 6 | **Created At** | `createdAt` | 1.5 / 130 | same date format |
   | 7 | **Program** | `program` | 1.2 / 110 | text or `--` |
   | 8 | **Site** | `site` | 1 / 90 | text or `--` |
   | 9 | **Scale (L)** | `scaleL` | 0.8 / 90 | number or `--` |

   `defaultColDef` is `sortable: false, filter: false, resizable: true` (`:274`) — **the table cannot be sorted or column-filtered at all**; all filtering is the toolbar above. Row heights 38/28 (comfortable/compact, `:350`), density read from `localStorage['runs_density']` but **there is no UI to change it** (`runs-view.tsx:84`, `:291`). Theme `themeBalham` + `colorSchemeDark`.

   **Filters** (`runs-filters.tsx`): search `"Search runs..."`; Status select — All Status / Pending / Running / Completed / Failed / Aborted / Draft / Archived; Group-by select — **Group by Experiment** / **Group by Status** / **No Grouping**; **More filters** disclosure opening a 6-track grid — All programs, All sites, All models, All anomaly profiles, All scales (`{n} L`), and a `Tag (exact match)` input. Result counter `Showing {a}–{b} of {n}` or "No matching runs". Active filters render removable `Badge` chips (Status, Search, Experiment, Scale, Program, Site, Model, Anomaly, Tag, Organism, Product, Campaign) + **Clear all**.

   **URL params** (`use-runs-filters.ts:17`): `status`, `search`, `program`, `site`, `scale_l`, `model`, `anomaly`, `tag`, `organism`, `product`, `campaign`, `experiment_id`, `page`.
4. **Actions** — **Export CSV** (icon-only below `sm`, `runs-filters.tsx:174`). Selection toolbar (sticky, blue, `selection-toolbar.tsx:33`): "{n} runs selected", **Clear selection**, **Compare** (disabled past `MAX_COMPARISON_RUNS = 12`), **Export CSV**, **Export JSON**, **Archive** (red, admin-gated). Pagination **Previous** / **Next** with "Page {x} of {y}".
5. **States** — Loading: PRESENT — `RunsSkeleton` (filter-bar bars + 12-row `RunsTableSkeleton` at `60vh`). Error: PRESENT — "Error loading runs: {msg}" + **Retry** (`runs-view.tsx:303-312`), plus `RunsViewErrorBoundary` with a stale-chunk branch ("Part of this page could not be downloaded…" + **Reload**). Empty: PRESENT and good — filtered variant "No runs match your filters" + **Clear filters**; virgin variant "No bioprocess runs yet" + the 3-step `ONBOARDING_STEPS` list + **Upload a CSV** (with ⌘U kbd) + **See a sample layout**.
6. **Modals** — one `Dialog`: **"Archive {n} runs?"** / "These runs leave the list. Nothing is deleted — filter by the archived status to find them again and restore them." with a capped name list, **Cancel** / **Archive runs** (`runs-view.tsx:355-387`).
7. **Real surface.**

### F.8 `(dashboard)/runs/[id]` — Run detail — `app/(dashboard)/runs/[id]/page.tsx:692`

**705 lines — by far the largest page file, and the only page that holds substantial view logic instead of delegating.**

1. **Purpose** — Everything about one run: metadata, chart, derived metrics, assays, curation, mappings, events.
2. **Components** — `Suspense` → `RunDetailContent` (`:421`). Sub-components defined *in the page file*: `RunDetailSkeleton` (`:106`), `LatestAnalysisSummary` (`:121`), `ExperimentLink` (`:180`), `OverviewTab` (`:241`), `EventsTab` (`:346`). Imported panels: `AnalysisTab`, `ArchivedRunBanner`, `AssaysTab`, `CurationPanel`, `DataTab`, `ExportBundleDialog`, `MappingReviewPanel`, `RunActionsMenu`.
3. **Data** — Breadcrumb `Runs / {run.name}`; `<h1>` run name + status `Badge`; a summary line "Started: … Ended: … Experiment: …" (`:614-625`).

   **Tabs — names and order** (`RUN_TABS`, `:56-64`; triggers `:636-656`; default `overview`, written to `?tab=` with `router.replace`, unknown values fall back):

   | Order | `?tab=` | Label | Panel |
   |---|---|---|---|
   | 1 | `overview` | **Overview** | `OverviewTab` (in-page) |
   | 2 | `data` | **Data** | `DataTab` |
   | 3 | `analysis` | **Analysis** | `AnalysisTab` |
   | 4 | `assays` | **Assays** | `AssaysTab` |
   | 5 | `quality` | **Quality** | `CurationPanel` |
   | 6 | `mappings` | **Mappings** | `MappingReviewPanel` |
   | 7 | `events` | **Events** | `EventsTab` (in-page) |

   The `TabsList` sits in `overflow-x-auto` with `w-max` (`:634`) — it scrolls horizontally on narrow screens rather than wrapping.

   - **Overview** — optional **Description** card; **Details** card `dl` with Status, Timezone, Start Time, End Time, Created, Updated, Experiment (tooltip'd link → `/runs?experiment_id=…`), then the corpus block Program / Site / Scale (L) / Organism / Product / Campaign (`CORPUS_DETAILS`, `:218`, suppressed entirely when a run carries none), then **Latest analysis** spanning 2 columns ("{type} · {status} · {ts} · {n} warnings" + **Open Analysis** link). Optional **Metadata** card for leftover `run_metadata` keys.
   - **Data** (`data-tab.tsx`, 252) — `PlotBuilder` + `RunTimeSeriesChart` (dynamic, `ssr:false`, ECharts was 219 kB) at `h-[300px] md:h-[450px]`, with an assay/sample scatter overlay. **PlotBuilder** (224 LOC): "Plotted variables" with per-axis groups `Y1..Y4`, unit label, a "mixed units" badge, a Checkbox + axis `Select` per variable, **Reset to auto**, and "{n} hidden". On mobile it collapses into a **Sheet** ("Variables & axes") with summary "{n} shown · {n} axes".
   - **Analysis** (`analysis-tab.tsx`, 459) — Card **"Derived metrics"** with a Quality fieldset (Good/Suspect/Bad checkboxes, last one locked), **Run analysis** and **Recompute** buttons. Table: **Result type | Variable | Value | Version | Method | State | Warnings**; State is `Stale` badge or "Current"; Warnings is a `Collapsible` "{n} warnings" / "None" / "--". Card **"Analysis runs"** — newest-first list with type, status badge, timestamp, quality filter, warning disclosure.
   - **Assays** (`assays-tab.tsx`, 331) — `AssayEntryForm` card **"Add Assay Result"** (Sample code, Sample time (h), Analyte select, Value, Unit, Quality, Method (optional), Preparation (optional), Dilution factor (optional), Deviation note (optional) → **Save assay result**). Card **"Assay Results"** table, sortable headers: **Sample | Time (h) | Analyte | Value | Unit | Method | Dilution | Quality | Created**. Method/Dilution/Created are `hidden md:table-cell`. Client paging at 100/page.
   - **Quality** (`curation-panel.tsx`, 451) — Card **"Data Quality Actions"**: Action select (Mark suspect / Mark invalid / Restore quality / Deviation note), **Measurement IDs** input (`"UUIDs separated by commas"` — a raw UUID paste field, notable UX debt), Reason/Note, **Apply**, **Edit value**. Card **"Curation History"** table: **Action | Status | Actor | Affected | Created | Reverse**.
   - **Mappings** (`mapping-review-panel.tsx`, 295) — Card **"Metric Mappings"** + **Refresh**. Table: **Column | Metric | Unit | Method | Confidence | Rows | State**. Metric cell is an assignable `Select` ("Assign metric…"); State is `Needs mapping` / `Confirmed` / a **Confirm** button.
   - **Events** — table **Type | Timestamp | Description | Created By**.
4. **Actions** — Header: **Compare** (→ `/analytics/compare?runs={id}`), **Export bundle…**, and a `⋯` **Run actions** dropdown (**Rename…**, **Archive…**, with denial reasons rendered as `DropdownMenuLabel` because disabled items can't show tooltips).
5. **States** — Loading: PRESENT, `RunDetailSkeleton` at both the Suspense boundary and in-content. 404: PRESENT — breadcrumb "Runs / Not Found", "Run not found" / "The run you're looking for doesn't exist or has been removed." + **Back to Runs**. Error: PRESENT + **Retry**. Archived: `ArchivedRunBanner` amber bar + **Restore as completed**. Every tab carries its own skeleton/empty/error; `RunDataEmptyState` is a strong one — "This run has no measurements to chart" with cause-specific copy and three CTAs (**Review column mapping** / **Open Data Library** / **Upload data**).
6. **Modals** — **Rename run** dialog; **Archive run** dialog; **Export bundle** dialog (7 checkboxes: Run metadata, Time series, Assay results, Events, Phases, Original files, Audit trail — the last admin-only; **Cancel** / **Download** / "Preparing…"); **Confirm Value Edit** dialog; **Reverse Curation Action** dialog; plus the mobile **Variables & axes** Sheet.
7. **Real surface** — the most complete in the app.

### F.9 `(dashboard)/analytics` — `app/(dashboard)/analytics/page.tsx:5`

1. **Purpose** — Workspace-level analytics summary.
2. **Components** — `Suspense` → `AnalyticsView` (17 LOC) → `AnalyticsSummary` (36) → `StatsCards` → `RecentAnalyses` (122) → `FacetBreakdown` (110) → a "Compare runs" CTA card.
3. **Data** — `<h1>` **"Bioprocess Analytics"** / "Workspace totals, the analyses you have run, and how your runs break down". Reuses the same 3 KPI tiles as the dashboard. **Recent analyses** table: **Run | Analysis | Method | Status | Warnings | Created**, description "The 20 newest analysis runs in this workspace". **Run breakdown** card: three hand-rolled CSS bar lists (**Program**, **Site**, **Product**), top 5 buckets each, scaled per-facet.
4. **Actions** — **Compare runs** → `/analytics/compare`; **Browse runs**; four separate **Try again** buttons.
5. **States** — Loading: PRESENT but inconsistent — the route's Suspense fallback uses raw `animate-pulse bg-muted` divs (`page.tsx:10-14`) while the children use `Skeleton`. Empty: PRESENT and well-written for both Recent analyses and Run breakdown. Error: PRESENT at three widget levels + a route `error.tsx`.
6. **Modals** — **NONE**. 7. **Real surface.** No filters, no date range, no tabs — a static summary.

### F.10 `(dashboard)/analytics/compare` — `app/(dashboard)/analytics/compare/page.tsx:5`

1. **Purpose** — Multi-run comparison workbench: up to 12 runs × N metrics on shared axes.
2. **Components** — `FeatureErrorBoundary featureName="Compare"` → `Suspense` → `ComparisonView` (**1,158 LOC — the largest component in the repo**). Charts are dynamic: `ComparisonChart` and `SmallMultiplesGrid` (`comparison-charts.tsx`, 310; virtualized with `react-window`).
3. **Data** — `<h1>` **"Compare Runs"**; selected-run chips; selected-metric chips. Main column: Card **"Analysis"** (`min-h-[520px]`) with subtitle "{n} runs · {n} metrics · {absolute|relative} time"; Card **"Series Table"** with a "{n} series" badge and columns **Run | Metric | Unit | Plotted | Raw | Latest | Quality**. Right rail (sticky `aside`): Card **"Runs"** (search, "{n} selected · max 12", "{n} matching runs", checkbox list, Previous/Next at 50/page), Card **"Metrics"** (chip buttons), Card **"Context"** (Event anchor / Phase filter / Requested unit, all "(optional)").
4. **Actions** — Three segmented `Toggle` groups: **Overlay**/**Grid**, **Absolute**/**Relative**, **Warn**/**Strict**. Buttons **Retry** (×3), **Previous**/**Next**, **Show all**, **Open Data Library**, **Upload data**, per-warning **Show details**/**Hide details**. **URL params**: `runs`, `metrics`, `align`, `view`, `mode`, `anchor`, `phase`, `unit` (`use-comparison-params.ts`, defaults omitted, `router.replace`).
5. **States** — Extremely thorough but **stylistically inconsistent**: the two dynamic-import fallbacks use `Skeleton`, while in-view loading uses hand-rolled `animate-spin` circles and `animate-pulse` divs. Empty: PRESENT and rich — `ComparisonEmptyResult` classifies into `no-data` / `filtered` / `no-match` with per-cause hints. Error PRESENT. The route Suspense fallback is the literal string **"Loading..."** (`page.tsx:8`).
6. **Modals** — **NONE**. The run picker is an inline sticky rail that merely stacks on mobile — no Sheet/Drawer. **The biggest responsive gap in the app.**
7. **Real surface** — the most complex, and the one most in need of decomposition.

### F.11 `(dashboard)/data-library` — `app/(dashboard)/data-library/page.tsx:3`

1. **Purpose** — Paginated list of every ingestion job in the workspace.
2. **Components** — `DataLibraryView` (296 LOC) → `PageContainer` → header + one Card → table + `TablePagination` (`label="Data source pages"`).
3. **Data** — `<h1>` **"Data Library"** / "The files this workspace has ingested, and the metric vocabulary they are mapped onto." (`:252-255`). Card **"Data sources"**, description "{n} ingestions, newest first". Columns: **Source | Run | Status | Rows | Size | Ingested**. Fallbacks: "Non-file source · {step}"; `—` for null rows; a `0 — review mappings` link for zero-row jobs. 25/page.
4. **Actions** — **Metric library** → `/data-library/metrics`; **Upload** → `/upload`; **Try again**; **Back to the first page**; **Upload a file**.
5. **States** — Loading: PRESENT but crude — a single `Skeleton h-64 w-full` block, **not table-shaped**. Empty: PRESENT — "Nothing ingested yet. Every CSV you upload appears here with the run it landed in." Error: PRESENT. Past-end-of-list: PRESENT.
6. **Modals** — **NONE**. 7. **Real surface.**

### F.12 `(dashboard)/data-library/metrics` — `app/(dashboard)/data-library/metrics/page.tsx:3`

1. **Purpose** — Master-detail metric catalog with admin CRUD.
2. **Components** — `MetricsPage` (209) → `MetricsHeader` + a two-pane flex: left `w-80` `MetricsList` (154) / `MetricsEmptyState` (36), right `MetricDetailPanel` (197) / `EmptySelectionState`; plus the `MetricForm` dialog (319) with `AlternativeNamesEditor` (75) and `SubMetricsEditor` (167).
3. **Data** — `<h1>` **"Metrics"** / "The vocabulary uploaded columns are mapped onto. Every metric here can be assigned to a column on a run's Mappings tab." Left rail: `"Search metrics..."`, an **Admin filters** box (**Include inactive**, **Include unreviewed**), collapsible category groups with count badges. Rows show `display_name` over `code`, plus `Inactive` / `Unreviewed` badges. Detail pane sections: **Description**, **Properties** (Type = "Time Series"/"Point Measurement", Molar Mass, Valid Range), **Alternative Names**, **Sub-Metrics**, Created/Updated footer.
4. **Actions** — **New**, **Edit**, **Delete**, **Mark Reviewed**, **Back to Data Library**, **Try Again**, **Clear search**. Delete uses a **native `window.confirm`** (`metrics-page.tsx:94`) — not an AlertDialog.
5. **States** — Loading: `MetricsSkeleton` in the left rail, but the **right pane renders an empty div** (`:124-136`). Detail pane has its own `MetricDetailSkeleton` and a `MetricDetailError` with **no retry button**. Empty list PRESENT; empty selection PRESENT ("Select a metric" / "Choose a metric from the list to view its details").
6. **Modals** — `MetricForm` **Dialog**, title **"Edit Metric"** / **"Create Metric"**. Contains a raw `<textarea>` (`metric-form.tsx:192`). Server errors surface only as toasts — **no inline error area in the dialog**.
7. **Real surface.** Category label drift: `CATEGORY_LABELS` is plural in `lib/category-helpers.ts` ("Process Variables") and singular in `metric-detail-panel.tsx:20` ("Process Variable").

### F.13–F.16 The four "Coming Soon" surfaces

`components/coming-soon.tsx` (45 LOC) is used by **exactly four pages**, each via an 14–18-line feature view. Layout: `min-h-[60vh]` centred column, icon in a `rounded-full bg-muted p-6`, `<h2 className="text-2xl font-semibold">` title, `max-w-md` description, a "Coming Soon" clock line, and an optional outline CTA. No `PageContainer`, no data, no loading/empty/error states, no modals.

| Route | View file | Title | Description | Icon | CTA |
|---|---|---|---|---|---|
| `/equipment` | `equipment-view.tsx` (18L) | Equipment Management | "Monitor and manage your bioprocess equipment, track maintenance schedules, and view equipment utilization." | `IconFlask2` | **View Runs** → `/runs` |
| `/projects` | `projects-view.tsx` (18L) | Project Management | "Organize and track your bioprocess projects, group related runs, and manage project milestones." | `IconFolder` | **View Runs** → `/runs` |
| `/reports` | `reports-view.tsx` (18L) | Reports & Insights | "Generate comprehensive bioprocess reports, export data for regulatory submissions, and gain insights from your experiments." | `IconReport` | **View Analytics** → `/analytics` |
| `/team` | `team-view.tsx` (14L) | Team Management | "Manage team members, assign roles, and configure collaboration settings for your organization." | `IconUsers` | **none** (the only one without a CTA) |

### F.17 `(dashboard)/upload` — `app/(dashboard)/upload/page.tsx:5`

1. **Purpose** — Send a bioreactor export; each file becomes a run.
2. **Components** — `Suspense fallback={<UploadViewSkeleton />}` → `UploadView` (149) → `FileUpload` (495) + a "Recent uploads" Card. Two-column `lg:grid-cols-[minmax(0,36rem)_minmax(0,1fr)]`.
3. **Data** — `<h1>` **"Upload"** / "Send a bioreactor export. Each file becomes a run you can plot, curate and compare." + a server-sourced `AcceptedFormats` line. Drop zone "Drag and drop a file here" / "Release to drop files" + **Browse for files**. Options: **File Kind** (Time-series (continuous) / Offline assay), **Data Timezone** (12 options). Success panel: "Upload Analysis Complete" / "Duplicate upload recognized" with **Rows Processed:**, **Columns Detected:**, **Time Ranges:**, and a **Metric Resolution** block (Auto-created / Ambiguous / Fallback / Needs mapping). Right card **"Recent uploads"** — "The last 5 ingestions in this workspace", filename + status badge + **View run**.
4. **Actions** — **Browse for files**, per-file **Remove**, **Upload**, **View run** (+ 2s auto-redirect), **See all data sources** → `/data-library`.
5. **States** — Loading: `UploadViewSkeleton` for the route; a progress bar during upload that **only ever reads 0% then 100%** (`file-upload.tsx:344-354` — `uploadProgress` is never incremented mid-flight). Recent uploads: `Skeleton h-24`, empty "Nothing uploaded yet. The first file you send appears here with the run it created.", error "Recent uploads could not load." Amber `role="alert"` banner on timezone-fetch failure.
6. **Modals** — **NONE**.
7. **Real surface** — but visually the **least design-system-conformant page in the app**: two raw `<select>` elements (`:265`, `:288`), a raw `<button>` with bespoke `hover:scale-105` styling (`:328`), hand-rolled green/red panels, `text-lg font-medium` headings instead of Card primitives. Also accepts `multiple` files but uploads only `selectedFiles[0]` (`:184`).

### F.18 `(dashboard)/admin/access-requests` — `app/(dashboard)/admin/access-requests/page.tsx:3`

1. **Purpose** — Platform-admin console for beta sign-up requests.
2. **Components** — `AccessRequestsView` (258) → header + `Tabs` + table + three dialogs.
3. **Data** — `<h1>` with `IconUserPlus` **"Access Requests"** / "People who asked for a fermPlot account. Approving one creates the account, a workspace they administer, and an invite link to set their password." Tabs: **Pending**, **Approved**, **Declined**. Columns: **Name | Email | Organization | Reason | Requested | Status | Actions**; missing org/reason render `—`.
4. **Actions** — Per row: **Approve**, **Decline** (pending); **Resend invite** (approved rows with a `user_id`). Plus **Retry**.
5. **States** — Auth loading returns a **bare `<PageContainer />` — a blank page, no skeleton** (`:82`). List loading is the plain text **"Loading…"** (`:154`) — **no skeleton**. Empty PRESENT: "No pending requests." Error PRESENT + **Retry**. Non-admin: "Platform administrators only" / "Access requests are reviewed by the people who run this fermPlot deployment."
6. **Modals** — three: **ApproveDialog** ("Approve {name}", Workspace name field, "Add to Demo Lab workspace" checkbox default ON, "Also grant platform admin" default OFF, **Approve and create account**); inline **decline Dialog** ("Decline {name}?", **Cancel**/**Decline**); **InviteLinkDialog** ("Invite link for {email}", read-only URL, **Copy**→**Copied**, **Done** — clipboard failure is silently swallowed, `:51-53`).
7. **Real surface.**

### F.19 Error / 404 surfaces

- **`app/error.tsx:15`** — route-segment boundary. Centred `max-w-lg` Card. lucide `AlertCircle` + **"Application Error"** / "An unexpected error has occurred. Our team has been notified and is working to resolve the issue." Shows a muted `font-mono` "Error Message:" block with `error.message`, and "Error ID: {digest}" when present. Footer: **Try Again** (`reset`) and **Go Home**. **Renders without the sidebar shell.** The "our team has been notified" claim is false — `console.error` only (see `components/error-boundary.tsx:36` `TODO: Integrate with error tracking service`).
- **`app/global-error.tsx:6`** — renders its own `<html><body>`. **"Critical Error"** / "A critical error occurred that prevented the application from loading properly." Buttons **Reload Application** and **Go to Homepage**. **No Card, no icon, no ThemeProvider** — so it is unstyled-by-token in dark mode. Debt.
- **`app/not-found.tsx:12`** — wraps itself in `WorkspaceAppShell` so the sidebar survives (`:14`). `text-6xl` **404**, `<h2>` **"Page Not Found"**, "Sorry, we couldn't find the page you're looking for. It might have been moved, deleted, or you entered the wrong URL." Buttons **Go Home** → `/` and **Go Back**.
- **`app/(dashboard)/analytics/error.tsx:16`** — the **only route-scoped `error.tsx` in the entire app**. Centred `max-w-lg` Card in a `container mx-auto min-h-[600px]` (the only surviving `container mx-auto`). **"Analytics Loading Error"** / "We couldn't load the analytics data. This might be due to a connection issue or temporary server problem." + "Technical Details:" + `error.message`. Buttons **Go Back** and **Retry**.

### F.20 `features/*` inventory — 12 directories, 12,520 non-test LOC

**`features/runs` — 4,132 LOC, the heaviest feature by 3×**
- **View**: `runs-view.tsx` (434) — list container, filter/selection/archive orchestration; exports `toRunView`. `runs-view-error-boundary.tsx` (60) — class boundary with a stale-chunk **Reload** branch.
- **components/**: `runs-table.tsx` (388) ag-grid wrapper · `runs-filters.tsx` (343) filter bar + chips · `selection-toolbar.tsx` (144) · `runs-empty-state.tsx` (71) · `runs-skeleton.tsx` (45) · `group-header-renderer.tsx` (61) · `analysis-tab.tsx` (**459**) · `curation-panel.tsx` (**451**) · `assays-tab.tsx` (331) · `mapping-review-panel.tsx` (295) · `assay-entry-form.tsx` (285) · `data-tab.tsx` (252) · `export-bundle-dialog.tsx` (232) · `plot-builder.tsx` (224) · `run-actions-menu.tsx` (207) · `archived-run-banner.tsx` (74) · `run-data-empty-state.tsx` (50).
- **hooks/**: `use-plot-layout.ts` (309) per-run axis assignment + persistence · `use-runs-filters.ts` (254) URL⇄filter state · `use-run-analysis.ts` (230) metrics + history, owns `ANALYSIS_WRITE_DENIED`/`ANALYSIS_READ_DENIED` · `use-runs-selection.ts` (124) cross-page selection · `use-experiment-names.ts` (63) · `use-experiments.ts` (35).
- **lib/**: `grouping.ts` (144) `GroupedRow` + group/expand helpers · `export.ts` (118) CSV/JSON export with formula-injection sanitising + `downloadBlob` · `workspace-role.ts` (55) role ladder + `permitsWorkspaceWrite` · `run-utils.ts` (36) status colours + `experimentIdLabel` · `run-write.ts` (30) the three denial sentences.
- **types/**: `index.ts` (84) — `RunStatus` enum (7 values), `RunView`, `RunsFilterState`, `GroupingOption`, `ExportOptions`.

**`features/comparison` — 2,164 LOC** · `comparison-view.tsx` (**1,158**, ~8 inline sub-components) · `components/comparison-charts.tsx` (310) overlay + virtualised small-multiples · `components/comparison-empty-result.tsx` (62) · `hooks/use-comparison-params.ts` (165) the URL state machine · `lib/comparison-chart-options.ts` (365) palettes + option builders + table rows · `lib/comparison-empty-state.ts` (140) 13 warning labels + classifier · `lib/comparison-warnings.ts` (124) UUID→run-name substitution.

**`features/data-library` — 1,529 LOC** · `data-library-view.tsx` (296) ingestion job list · `components/`: `metric-form.tsx` (319), `metrics-page.tsx` (209) master-detail shell, `metric-detail-panel.tsx` (197), `sub-metrics-editor.tsx` (167), `metrics-list.tsx` (154), `alternative-names-editor.tsx` (75), `metrics-empty-state.tsx` (36), `metrics-skeleton.tsx` (24) · `hooks/`: `use-metric-mutations.ts` (88) CRUD + all toast copy, `use-metrics.ts` (74), `use-ingestion-jobs.ts` (34), `use-metrics-admin.ts` (16), `use-metric-detail.ts` (12) · `lib/category-helpers.ts` (59) · `types/index.ts` (14).

**`features/auth` — 737 LOC** · `set-password-form.tsx` (236) shared token→password card · `request-access-form.tsx` (161) · `login-form.tsx` (134) · `forgot-password-form.tsx` (116) · `accept-invite-form.tsx` (46) and `reset-password-form.tsx` (44), both thin copy-wrappers. No hooks/lib/types.

**`features/upload` — 662 LOC** · `components/file-upload.tsx` (**495**) the whole drop-zone/options/progress/summary machine · `upload-view.tsx` (149) page composition + `AcceptedFormats` + `RecentUploads` · `upload-view-skeleton.tsx` (18).

**`features/access-requests` — 579 LOC** · `access-requests-view.tsx` (258) · `components/approve-dialog.tsx` (118, exports `defaultWorkspaceName`) · `components/invite-link-dialog.tsx` (97) · `hooks/use-access-requests.ts` (106) list, pending-count (sidebar badge, 60s poll), approve/decline/resend.

**`features/analytics` — 348 LOC** · `analytics-view.tsx` (17) · `components/recent-analyses.tsx` (122) · `components/facet-breakdown.tsx` (110) · `components/analytics-summary.tsx` (36) · `hooks/use-recent-analyses.ts` (63), `RECENT_ANALYSES_LIMIT = 20`.

**`features/dashboard` — 140 LOC — hooks only, no view, no components.** `hooks/use-dashboard-data.ts` (140): `ACTIVITY_SOURCE_LIMIT=10`, `STATS_WINDOW_DAYS=7`, `USAGE_WINDOW_DAYS=14`, `utcDayKeys`, `windowStart`, `useWorkspaceRunFacets`, `useDashboardStats`, `useDashboardActivity`, `useDashboardUsage`. **The widgets themselves live in `components/dashboard/`, not here** — an inconsistency with every other feature.

**`features/equipment` / `projects` / `reports` / `team` — 18 / 18 / 18 / 14 LOC.** Each is a single `*-view.tsx` returning `<ComingSoon>`.
### F.21 Supplementary surface detail

**Global modals (mounted by the shell, `workspace-app-shell.tsx:91-94`)**

| Modal | Content |
|---|---|
| `SearchModal` (426 LOC) — `⌘K` | Placeholder "Search runs, filters, and pages…". Result groups: **Recent**, **Runs**, **Filters** ("Filter runs by {field}: {value}" — deep-links into `/runs?<facet>=`), **Pages** (Dashboard, Runs, Upload, Analytics, Compare). Errors: "Filter suggestions are unavailable.", "Run search failed. Try again.", "Searching…". Hand-built on `Dialog` — there is no `command` primitive. |
| `HelpModal` (`help-modal.tsx:53-111`) | "Get Help" — a **Getting started** list of the 3 `ONBOARDING_STEPS` (`lib/onboarding.ts:7-11`), a **Show keyboard shortcuts** button, and **Reference** links: **Documentation** (only when `NEXT_PUBLIC_DOCS_URL` is set) and **Database reference** → `/api/docs/database`. |
| `KeyboardShortcutsModal` (79 LOC) | Cheat sheet, `<kbd>` chips grouped by category (navigation / actions / modals). |
| `SettingsModal` (35 LOC) | "Settings — Preferences for this browser." Contains **only** `ThemeToggle`. |

**Run detail, Data tab — chart export dropdown** (`data-tab.tsx`): **Export** → **SVG (1200×400)** and **PNG (2400×800 @2x)**. Also an amber banner "The assay overlay is incomplete…" when the overlay is truncated or unavailable.

**Metric catalog categories** (`features/data-library/lib/category-helpers.ts` — `CATEGORY_LABELS`, `CATEGORY_ORDER`): **Process Variables · Offline Assays · Calculated · Derived**. Detail-panel badges: category badge, plus **Needs Review** (amber) / **Reviewed** (green).

**Compare layout grid**: `xl:grid-cols-[1fr_360px]` — a fixed **360px** sticky right rail beside a fluid main column. Below `xl` the rail simply stacks.

**Runs list — filters reachable only by URL:** the toolbar exposes program / site / model / anomaly / scale / tag, but **organism, product and campaign have no UI control** — they are only reachable through the command palette's "Filters" group or a hand-written URL, even though they render as removable chips once set.

**Run-detail per-tab state coverage** (skeleton / empty / error):

| Tab | Skeleton | Empty copy | Error |
|---|---|---|---|
| Data | chart-height skeleton | `RunDataEmptyState` — "This run has no measurements to chart" + 3 CTAs | **Retry** |
| Analysis | row skeletons | rich empty copy | **Try again** |
| Assays | `h-40` | "No assay results recorded for this run." | — |
| Quality | `h-40` | "No curation actions recorded for this run." | **a plain red `<p>`, no retry** |
| Mappings | `h-56` | "No metric mappings recorded for this run." | amber notice when catalog empty |
| Events | `h-48` | "No events recorded for this run." | **Retry** |

The page-level run-detail error retry is an **unstyled text `<button>`** (`runs/[id]/page.tsx:530-545`) rather than a `Button`.

**Complexity hotspots — the ten files a redesign will spend the most time in:**

| # | File | LOC |
|---|---|---|
| 1 | `features/comparison/comparison-view.tsx` | **1,158** |
| 2 | `app/(dashboard)/runs/[id]/page.tsx` | **705** |
| 3 | `components/ui/sidebar.tsx` | 672 |
| 4 | `features/upload/components/file-upload.tsx` | 495 |
| 5 | `features/runs/components/analysis-tab.tsx` | 459 |
| 6 | `features/runs/components/curation-panel.tsx` | 451 |
| 7 | `features/runs/runs-view.tsx` | 434 |
| 8 | `components/modals/search-modal.tsx` | 426 |
| 9 | `features/runs/components/runs-table.tsx` | 388 |
| 10 | `features/runs/components/runs-filters.tsx` | 343 |

**Dead code:** `components/error-boundary.tsx` (82 LOC) is exported but imported nowhere — only `feature-error-boundary.tsx` is wired in.

**Orphaned preference:** `localStorage['runs_density']` (comfortable 38px / compact 28px row height) is read by `runs-view.tsx:84-93` and honoured by the grid, but **no UI anywhere lets a user change it**.
---

## G. Data-visualisation surfaces

Libraries: `echarts ^5.6.0` + `echarts-for-react ^3.0.2`, `ag-grid-community ^33.3.0` + `ag-grid-react ^33.3.0`, `react-window ^1.8.10` (virtualisation). Path shorthand below: `$SRC` = `~/repos/fermplot-redesign/frontend/src`.

### G.1 The three chart surfaces

| Surface | Component | Route | Mount |
|---|---|---|---|
| Run detail → **Data** tab | `RunTimeSeriesChart` — `$SRC/components/charts/run-time-series-chart.tsx:54` | `/runs/[id]` | `next/dynamic`, `ssr:false`, skeleton `h-[300px] md:h-[450px] w-full` (`features/runs/components/data-tab.tsx:30-35`) — ECharts was 219 kB of first load |
| Analytics → **Compare** (overlay + grid) | `ComparisonChart` / `SmallMultiplesGrid` — `$SRC/features/comparison/components/comparison-charts.tsx:43, 177` | `/analytics/compare` | `next/dynamic` (`comparison-view.tsx:57-63`); switched by `viewMode === 'overlay' \| 'grid'` |
| Dashboard → **Activity** card | `UsageChart` — `$SRC/components/dashboard/usage-chart.tsx:158` | `/` | `next/dynamic` in `widget-registry.tsx:10-14`, skeleton `h-[478px] w-full` — ECharts was 188 kB of first load |

Offscreen (no DOM): `exportRunChart` — `$SRC/components/charts/export-run-chart.ts:119`.

`/analytics` itself has **no ECharts** — `features/analytics/components/facet-breakdown.tsx:40-46` draws hand-rolled CSS bars (`h-2 rounded-full bg-muted` track, `h-2 rounded-full bg-primary` fill, width via inline style).

### G.2 Chart types and registered ECharts modules

| File | `echarts.use([...])` | Types |
|---|---|---|
| `run-time-series-chart.tsx:24-33` | `ToolboxComponent, TooltipComponent, GridComponent, LegendComponent, DataZoomComponent, LineChart, ScatterChart, CanvasRenderer` | **line** (one per variable) + **scatter** (assay overlay) |
| `export-run-chart.ts:26-36` | same + `SVGRenderer` | same |
| `comparison-charts.tsx:28-36` | `AxisPointerComponent, TooltipComponent, GridComponent, LegendComponent, DataZoomComponent, LineChart, CanvasRenderer` | **line** only |
| `usage-chart.tsx:28` | `BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer` | **bar** (2 series, side-by-side, not stacked) |

On-screen renderer is always **Canvas**; SVG is used only in the export path. **No pie, area, heatmap, box-plot, radar, gauge, or map anywhere.**

### G.3 Series palettes — three unrelated hardcoded sets

> **The `--chart-1..5` design tokens in `globals.css:69-73, 103-107` are referenced by no chart file.** They are dead tokens. Every chart colour in the product is a hardcoded hex.

**(a) Run time-series** — `$SRC/components/charts/run-time-series-layout.ts:112-136`. Indexed by position in `data.variables`, cycled past 10. The PlotBuilder swatch reads the same arrays via `seriesColorFor()` (`:139-142`).

| # | Light `SERIES_COLORS` (`:112-123`) | Dark `SERIES_COLORS_DARK` (`:125-136`) |
|---|---|---|
| 0 | `#2563eb` | `#60a5fa` |
| 1 | `#22c55e` | `#34d399` |
| 2 | `#f59e42` | `#fbbf24` |
| 3 | `#a855f7` | `#c084fc` |
| 4 | `#ec4899` | `#f472b6` |
| 5 | `#14b8a6` | `#2dd4bf` |
| 6 | `#f43f5e` | `#fb7185` |
| 7 | `#8b5cf6` | `#a78bfa` |
| 8 | `#06b6d4` | `#22d3ee` |
| 9 | `#84cc16` | `#a3e635` |

`#f59e42` (light index 2) is **not** a Tailwind stop (orange-400 is `#fb923c`, amber-400 `#fbbf24`); every other value is a Tailwind v3 500 (light) / 400 (dark) stop.

**(b) Comparison chart** — `$SRC/features/comparison/lib/comparison-chart-options.ts:9-33`. A **different** palette (Tailwind 600 light / 400 dark), passed both as top-level `color: colors` (`:241`) and per-series `itemStyle.color` (`:305`).

| # | Light (`:9-20`) | Dark (`:22-33`) |
|---|---|---|
| 0 | `#2563eb` | `#60a5fa` |
| 1 | `#16a34a` | `#4ade80` |
| 2 | `#f97316` | `#fb923c` |
| 3 | `#9333ea` | `#c084fc` |
| 4 | `#db2777` | `#f472b6` |
| 5 | `#0891b2` | `#22d3ee` |
| 6 | `#65a30d` | `#a3e635` |
| 7 | `#dc2626` | `#f87171` |
| 8 | `#4f46e5` | `#818cf8` |
| 9 | `#0f766e` | `#2dd4bf` |

**(c) Usage bar chart** — `$SRC/components/dashboard/usage-chart.tsx:45-48`: `runs: '#3b82f6'`, `ingestions: '#0d9f74'`. Identical in light and dark. Comment at `:42-44` notes the green moved from `#10b981` for 3:1 contrast.

**Chart chrome — also hardcoded, and duplicated across builders:**

| Element | Run chart (`run-time-series-option.ts`) | Comparison (`comparison-chart-options.ts`) | Usage bars (`usage-chart.tsx`) |
|---|---|---|---|
| axis line / labels / names | light `#333`, dark `#e5e7eb` (`:122`) | light `#333333`, dark `#e5e7eb` (`:202`) | light `#333`, dark `#ccc` (`:101`) |
| gridlines | light `#e5e7eb`, dark `#27272a` (`:123`) | light `#e5e7eb`, dark `#27272a` (`:203`) | light `#eee`, dark `#333` (`:102`) |
| tooltip bg | light `#fff`, dark `#23272e` (`:175`) | light `#ffffff`, dark `#23272e` (`:245`) | ECharts default |
| tooltip border | light `#d1d5db`, dark `#52525b`, width 1 (`:176-177`) | same (`:246-247`) | default |
| axisPointer label bg | — | light `#f4f4f5`, dark `#3f3f46` (`:252`) | — |
| chart background | `'transparent'` (`:171`) | `'transparent'` (`:240`) | unset |
| toolbox icon | `iconStyle.borderColor = axisColor` (`:192`) | no toolbox | no toolbox |

### G.4 Run time-series chart — full option spec (`run-time-series-option.ts:116-271`)

| Aspect | Value |
|---|---|
| **xAxis** (`:258-267`) | `type:'value'`, `name:'Time (h)'`, `nameLocation:'middle'`, `nameGap: 30` |
| **yAxis** (`:149-168`) | one per drawn axis (**max 4**): `type:'value'`, `name: axisTitle(...)`, `nameLocation:'middle'`, `nameGap: 45` (`Y_AXIS_NAME_GAP`, `:46`), `position`/`offset` from `axisLayout()`. **Axis line is coloured by the first series on that axis when >1 axis is drawn** (`:158-162`); `splitLine` only on axis index 0 (`:165`) |
| **grid** (`:198-204`) | `left/right` = pixel values from the layout engine; `bottom: 70` (`X_AXIS_BAND_PX 26` + `ZOOM_SLIDER_BAND_PX 44`) or `26` with no slider; `top: 50`; `containLabel: true` |
| **tooltip** (`:172-178`) | `trigger:'axis'`, no custom formatter |
| **legend** (`:179-183`) | `type:'scroll'`, `top: 0`. Media rules (`:217-257`): at `maxWidth 600` → `itemWidth 18`, `pageIconSize 10`, label `width 120`, `overflow:'truncate'`, `ellipsis:'…'`, legend tooltip on; default → `itemWidth 25`, `pageIconSize 15`, `overflow:'none'` |
| **toolbox** (`:187-193`) | `dataZoom: { yAxisIndex: 'none' }` (x-only box zoom) + `restore: {}`. **`saveAsImage` deliberately removed** (`:184-186`) in favour of the Export menu |
| **dataZoom** (`:205-208`) | `[{ type:'inside', start:0, end:100 }, { type:'slider', start:0, end:100 }]`; slider omitted on export |
| **series** (`run-time-series-options.ts:111-146`) | `{ type:'line', smooth:true, showSymbol: nonNullCount <= 50, symbol: markerSymbolFor(axisIndex, seriesIndex), yAxisIndex, itemStyle:{color}, emphasis:{focus:'series'}, connectNulls:false }`. **No `lineStyle.width` → ECharts default 2px.** Marker cycle `['circle','rect','triangle','diamond','pin','arrow']` (`layout.ts:144`), offset by axis index; `MAX_MARKER_POINTS = 50` |
| **assay overlay** (`run-time-series-options.ts:69-109`) | `type:'scatter'`, `symbolSize: 10`, same colour as the matching line, name `"<display name> (assay)"`, placed on that variable's y axis |
| **series name** | `formatMetricLabel(display_name, unit)` (`$SRC/lib/units.ts:85-107`) → `"Name (unit)"` with duplicate-unit stripping |
| **height** | `RUN_CHART_HEIGHT_CLASS = 'h-[300px] md:h-[450px]'` (`run-chart-height.ts:26`); the ECharts element itself is inline `height:100%, width:100%` |
| **`notMerge={true}`** (`chart.tsx:121`) | every option rebuild resets zoom — hence the width is floored to `WIDTH_STEP_PX = 50` and only measured when >1 axis is drawn |
| **Not used anywhere** | brush · markLine / markArea · visualMap · `sampling` · `large` mode · `progressive`. Animation is ECharts default (on); only the export sets `animation:false` |

**Multi-axis layout engine** — `$SRC/components/charts/run-time-series-layout.ts`, ported from the legacy Plotly/Dash app:
- Up to `MAX_AXES = 4` y axes (`:101`); axis 1 left, axes 2–4 right with pixel `offset`s (`:257-262`).
- Plotly domain table `WIDTH_BREAKPOINTS` (`:27-49`) → px in `axisLayout(width, usedAxes)` (`:236-264`): reserve `AXIS_NAME_ROOM_PX = 60` per side (capped at `width/4`); `UNMEASURED_WIDTH_PX = 800` fallback.
- Default assignment: **one axis per unit**, first-seen order; units past the 4th fold into axis 4 with `mixed: true` (`:283-304`).
- Axis titles (`:367-381`): single-unit axis → the unit alone (or `Name (unit)` for a lone variable); mixed/unitless → up to `MAX_TITLE_NAMES = 3` names then `, …`.

### G.5 Comparison chart spec (`comparison-chart-options.ts:190-365`)

- `useUTC: true` (`:239`). xAxis is `type:'time'` in absolute mode (name `'Timestamp (UTC)'`) else `'value'` (`'Time (h)'`), `nameGap: 32`. Time ticks from `TIME_AXIS_TICK_FORMAT` (`:112-121`); numeric ticks via `formatAxisTick` (`:96-103`, `toPrecision(3)` for ≥100 or <0.01).
- yAxis single (`:286-293`) with optional shared `min`/`max` from metric extents (grid mode) — this is what makes small multiples comparable.
- tooltip `trigger:'axis'`, `axisPointer:{ type:'cross' }` (`:242-249`); `axisPointer.link: [{ xAxisIndex:'all' }]` (`:250-253`) → **synced crosshair across panels**.
- legend `type:'scroll'`, `top: 0`, tooltip `extraCssText:'max-width: 320px; white-space: normal; overflow-wrap: anywhere;'`; media rules at 600px as above.
- grid: overlay `left:'3%' right:'4%' bottom:'16%'(slider)|42 top: 48(legend)|16`; compact `left:44 right:16`.
- dataZoom modes `'slider' | 'inside' | 'none'` (`:211-233`), `yAxisIndex:'none'`.
- series: `type:'line'`, `smooth:false`, **`lineStyle.width: 2.5` overlay / `2` compact** (`:302`), `showSymbol: data.length <= 1`, `connectNulls:false`, `emphasis.focus:'series'`. No toolbox.
- **Sizes** (`comparison-charts.tsx`): overlay `height: 420`; small-multiple panel `height: 240` inside a card `rounded-lg border bg-background` with a `border-b px-3 py-2` header; grid rows **virtualised with `react-window` `FixedSizeList`**, `GRID_PANEL_HEIGHT = 320`, `GRID_ROW_GAP = 16`, list height `min(760, rows × 336)`; columns 1 / 2 / 3 at `<768 / ≥768 / ≥1280` window width; charts linked with `echarts.connect(groupId)` (`:96-113`).
- **Downsampling is server-side** (`series_downsampled` warning, `max_points_per_series` — `comparison-warnings.ts:80-81, 110`); no client `sampling`.

### G.6 Usage bar chart spec (`usage-chart.tsx:100-156`)

`legend: { bottom: 0, icon:'roundRect', itemHeight: 8, itemWidth: 12 }` · tooltip `trigger:'axis'`, `axisPointer:{type:'shadow'}`, custom HTML `formatUsageTooltip` (`:70-79`) · grid `left:'3%' right:'4%' bottom:28 containLabel:true` · xAxis `type:'category'`, `boundaryGap:true`, labels via `Intl.DateTimeFormat('en-US',{month:'short',day:'2-digit',timeZone:'UTC'})` · yAxis `minInterval: 1` · bars `itemStyle.borderRadius:[3,3,0,0]`, `barMaxWidth: 14` · height inline `'350px'`.

### G.7 Interaction patterns per chart

| Chart | Zoom | Pan | Brush | Legend | Tooltip | Crosshair | Export |
|---|---|---|---|---|---|---|---|
| Run time-series | toolbox box-zoom (x only) + `inside` + `slider` + `restore` | inside drag | ✗ | scrollable, responsive item sizing | axis-trigger | ✗ | Export menu (SVG/PNG) |
| Comparison overlay | `inside` + `slider` | inside drag | ✗ | scrollable, wrapped tooltip | axis-trigger | `cross`, linked across panels | ✗ |
| Comparison grid | `inside` only, synced via `echarts.connect` | inside drag | ✗ | per panel | axis-trigger | linked | ✗ |
| Usage bars | ✗ | ✗ | ✗ | bottom, roundRect | axis + shadow pointer, custom HTML | ✗ | ✗ |

### G.8 Dark mode in the chart layer

All three chart components **and** the PlotBuilder and the AG Grid wrapper call `useTheme()` from `next-themes` and pass `resolvedTheme === 'dark'` into a pure option builder:

`run-time-series-chart.tsx:14, 60, 104` · `comparison-charts.tsx:14, 44, 46, 124, 127` · `usage-chart.tsx:15, 159, 179` · `plot-builder.tsx:3, 61, 63` (swatches) · `runs-table.tsx:29, 129, 348` (AG Grid theme).

So charts **do** re-render on theme change — but by **swapping hardcoded hex arrays**, not by reading CSS variables. Consequence for a redesign: a token-level rebrand will not touch a single chart pixel until these arrays are rewired. The export path always renders light (`isDark: false`, `export-run-chart.ts:137`).

### G.9 Chart export flow

1. **UI** — `data-tab.tsx:227-241`: a `DropdownMenu` with trigger `<Button variant="outline" size="sm">Export</Button>` and two items, **SVG (1200×400)** and **PNG (2400×800 @2x)**. Errors render into `<output className="text-sm text-destructive">`.
2. **Handler** — `exportChart` (`data-tab.tsx:139-169`) lazily imports `export-run-chart` and passes the **current** layout + assay overlay, so the export matches what is on screen.
3. **Renderer** — `exportRunChart` (`export-run-chart.ts:119-177`): `echarts.init` on a detached div with `renderer: 'svg' | 'canvas'`. `EXPORT_WIDTH_PX = 1200`, `EXPORT_HEIGHT_PX = 400` (`:44-45`), `EXPORT_PIXEL_RATIO = 2` (`:48`), `EXPORT_BACKGROUND = '#ffffff'` (`:55`). Overrides `animation:false`, `toolbox:{show:false}`, `dataZoom:[]`, `drawsZoomSlider:false` (full range, no slider band). SVG via `renderToSVGString()` → Blob URL; PNG via `getDataURL({type:'png', pixelRatio:2, backgroundColor:'#ffffff'})`. Filename `<slug(runName)>-<YYYY-MM-DD>.<ext>`.

The docblock at `export-run-chart.ts:1-6` records the size is **verbatim from the legacy Dash app's `toImageButtonOptions`** so figures still drop into existing report templates. That is a hard constraint on any redesign of the export.

### G.10 The plot builder (`$SRC/features/runs/components/plot-builder.tsx:53-224`)

Rendered above the chart in `data-tab.tsx:217-224`. Controls:

- **Per-axis header** (`:98-116`) — colour swatch `size-2.5 shrink-0 rounded-full` with inline `backgroundColor` (colour = first visible variable via `seriesColorFor`), label `Y{id}` (`text-xs font-medium`) + unit (`ml-1 text-muted-foreground`, fallback `NO_UNIT_KEY = '—'`), and a `<Badge variant="outline" className="text-amber-700 dark:text-amber-300">mixed units</Badge>` when `axis.mixed`.
- **Per-variable chip** (`:118-163`) — `flex items-center gap-2 rounded-md border px-2 py-1` containing a shadcn `Checkbox` (show/hide), a `Label` (`cursor-pointer text-sm font-normal`), and, only when visible, a `Select` (`SelectTrigger size="sm" className="h-7 px-2"`) offering `Y1..Y{n+1}` — existing axes plus one new, capped at 4 (`axisOptions` `:48-51`).
- **Reset** — `<Button variant="outline" size="sm" disabled={!isCustom}>Reset to auto</Button>`.
- **Desktop shell** (`:210-223`) — `<section aria-label="Plot builder" className="rounded-md border p-3">`, heading "Plotted variables" (`text-sm font-medium`), "{n} hidden" counter (`text-xs text-muted-foreground`).
- **Mobile** (`:173-208`) — collapses into a `Sheet side="bottom" className="max-h-[85svh]"` opened by `<Button variant="outline" size="sm">Variables & axes</Button>`, with a summary line "{shown} shown · {axes} axis/axes". **The only component in the app that properly switches to a Sheet on mobile.**

There is **no** metric picker beyond the run's own variables, **no** series-style config (colour, width and marker are not user-editable), and **no** chart-type switch.

**Persistence** — `$SRC/features/runs/hooks/use-plot-layout.ts:203-309`: `localStorage` key `fermplot.plot-layout.v1.<workspaceId>.<runId>`. Client-only; **no backend preference model**. Reads are validated with `PlotLayoutSchema.safeParse`; corrupt data falls back to auto. A stored layout is `reconcile()`d onto the current variables then `normalize()`d (drops empty axes, dedupes, renumbers ids 1..n, re-derives `unit`/`mixed`). `isCustom = stored !== null` drives the Reset button.

**Schema** — `$SRC/lib/validation/plot-layout.schema.ts:9-28`:
```ts
AxisIdSchema         = 1 | 2 | 3 | 4
PlotLayoutAxisSchema = { id: AxisId, unit: string|null, variables: string[], mixed?: boolean }
PlotLayoutSchema     = { axes: PlotLayoutAxis[] (max 4), hidden: string[] }
```

### G.11 AG Grid — one surface, zero theme overrides

The **only** `<AgGridReact>` mount in the app is `$SRC/features/runs/components/runs-table.tsx:358-385` (plus its cell renderer `group-header-renderer.tsx` and the dynamic import in `runs-view.tsx:36-39`).

**There are no AG Grid CSS imports anywhere** — not in `globals.css`, not in any component. Theming is entirely the v33 Theming API object.

| Aspect | Value | Line |
|---|---|---|
| Theme | `themeBalham` (light) / `themeBalham.withPart(colorSchemeDark)` (dark), chosen on `resolvedTheme` | `:8, 22, 348`; `theme={themeClass}` `:360` |
| `withParams` overrides | **none** — no `--ag-*` variables, no `withParams()` call at all | — |
| Wrapper class | `ag-theme-balham h-full min-h-[360px] w-full` — **the legacy class name is vestigial**; no matching CSS exists | `:357` |
| Row height | `28` compact / `38` comfortable | `:350` |
| Header height | `30` compact / `40` comfortable | `:351` |
| Density source | `localStorage['runs_density']`, default comfortable — **no UI toggle sets it** | `runs-view.tsx:84-93, 291, 403` |
| `animateRows` | `true` | `:364` |
| `defaultColDef` | `{ sortable:false, filter:false, resizable:true, suppressHeaderMenuButton:true }` | `:274-282` |
| Overlays | `loadingOverlayComponent: () => <div>Loading runs...</div>`, `noRowsOverlayComponent: () => <div>No runs found</div>` — **both unstyled**; the no-rows one is unreachable (the empty state replaces the grid) | `:370-371` |
| Column sizing | `sizeColumnsToFit()` on ready (100 ms), on window resize, and 50 ms after a group toggle | `:135, 139, 143, 147` |

Registered modules (`:38-51`): `ClientSideRowModelModule, ValidationModule, CellStyleModule, TextFilterModule, NumberFilterModule, DateFilterModule, ExternalFilterModule, RowStyleModule, TooltipModule, RowApiModule, RowSelectionModule, ColumnAutoSizeModule`. The filter modules are registered but **every column has `filter:false`** — filtering is server-side via the toolbar.

**Grouping is hand-rolled, not AG Grid row grouping**: `groupData()` (`$SRC/features/runs/lib/grouping.ts:106-124`) flattens runs into `GroupedRow[]` with `rowType: 'group' | 'data'`. Status group order is `['running','completed','failed','aborted','pending']` (`:90`). Expand state lives in React (`expandedGroups` Set). **No aggregation.**

`GroupHeaderRenderer` (`group-header-renderer.tsx:26-59`) — a full-width `<button>`: `flex items-center gap-1.5 py-1.5 px-1.5 w-full` + `bg-gray-50 dark:bg-gray-800/50` + `border-l-4 border-blue-500` + `cursor-pointer hover:bg-gray-100 dark:hover:bg-gray-700/50 transition-colors duration-150`; chevron `h-4 w-4 text-gray-600 dark:text-gray-400`; name `font-semibold text-gray-900 dark:text-gray-100`; count pill `inline-flex items-center px-1.5 py-0.5 ml-1 rounded-full text-xs font-medium bg-blue-100 text-blue-800 dark:bg-blue-900/50 dark:text-blue-300`.

**Selection** (`rowSelection` `:295-305`): `mode:'multiRow'`, checkboxes only on data rows, `headerCheckbox:true`, `hideDisabledCheckboxes:true`, `enableClickSelection:false`. Selection is merged with off-page ids (`mergeVisibleSelection` `:107-117`). Selection column: `width:50, pinned:'left', resizable:false, suppressSizeToFit:true`.

**Pagination** is not AG Grid's: server offset paging at `RUNS_PAGE_SIZE = 50`, rendered by the shared `$SRC/components/table-pagination.tsx:22-65` — `<nav className="flex items-center justify-between gap-3 border-t pt-3">`, "Page X of Y" (`text-sm text-muted-foreground`), two `variant="outline" size="sm"` buttons.

### G.12 AG Grid vs shadcn `<Table>` — 1 surface vs 9

`$SRC/components/ui/table.tsx`: row `hover:bg-muted/50 data-[state=selected]:bg-muted border-b transition-colors` (`:46`), head `text-foreground h-10 px-2 text-left align-middle font-medium whitespace-nowrap` (`:59`), cell `p-2 align-middle whitespace-nowrap` (`:72`), wrapper `relative w-full overflow-x-auto` (`:7`).

| Surface | Engine | Columns |
|---|---|---|
| **Runs library `/runs`** | **AG Grid (Balham)** | Name, Status, Start, End, Duration, Created, Program, Site, Scale |
| Run detail → Events | shadcn Table | Type, Timestamp, Description, Created By |
| Run detail → Assays | shadcn Table (client sort, 100/page, `hidden md:table-cell` on Method/Dilution/Created) | Sample, Time (h), Analyte, Value, Unit, Method, Dilution, Quality, Created |
| Run detail → Analysis | shadcn Table | Result type, Variable, Value, Version, Method, State, Warnings |
| Run detail → Curation history | shadcn Table | Action, Status, Actor, Affected, Created, Reverse |
| Run detail → Mappings | shadcn Table | Column, Metric, Unit, Method, Confidence, Rows, State |
| Compare → Series Table | shadcn Table | Run, Metric, Unit, Plotted, Raw, Latest, Quality |
| Data library → Sources | shadcn Table + `TablePagination` | Source, Run, Status, Rows, Size, Ingested |
| Admin → Access requests | shadcn Table | Name, Email, Organization, Reason, Requested, Status, Actions |
| Analytics → Recent analyses | shadcn Table | Run, Analysis, Method, Status, Warnings, Created |

The two systems have different header heights (40/30 vs `h-10` = 40px but different padding), different type ramps, different hover and border colours, and Balham is not wired to the app's OKLCH tokens at all. **Unifying them is one of the highest-value redesign moves.**

### G.13 Status → colour mapping, exhaustively

**Badge has only 4 stock variants** (`ui/badge.tsx:12-17`) — `default` (bg-primary), `secondary`, `destructive`, `outline`. **No success / warning / info variant.** Every coloured status is therefore a raw-palette `className` layered on top; for run status it is layered on `default`, so `border-transparent` persists and those badges are borderless.

**(a) Run status** — `RunStatus`: `pending | running | completed | failed | aborted | draft | archived` (`$SRC/features/runs/types/index.ts:1-18`). **Two independent, byte-identical copies of `getStatusColor` exist:**

| Status | Exact class string | `features/runs/lib/run-utils.ts` | `app/(dashboard)/runs/[id]/page.tsx` |
|---|---|---|---|
| `completed` | `text-green-600 bg-green-100 dark:text-green-400 dark:bg-green-900` | `:6` | `:79` |
| `running` | `text-blue-600 bg-blue-100 dark:text-blue-400 dark:bg-blue-900` | `:8` | `:81` |
| `failed` | `text-red-600 bg-red-100 dark:text-red-400 dark:bg-red-900` | `:10` | `:83` |
| `aborted` | `text-orange-600 bg-orange-100 dark:text-orange-400 dark:bg-orange-900` | `:12` | `:85` |
| `pending` | `text-gray-600 bg-gray-100 dark:text-gray-400 dark:bg-gray-900` | `:21` (default branch) | `:87` |
| `archived` | `text-amber-700 bg-amber-100 dark:text-amber-300 dark:bg-amber-900` | `:17` | `:89` |
| `draft` | `text-slate-600 bg-slate-100 dark:text-slate-300 dark:bg-slate-800` | `:19` | `:91` |
| unknown | gray (as pending) | `:21` | exhaustive `never` `:93` |

Consumers: `runs-table.tsx:104`, `runs/[id]/page.tsx:282, 584` — all `<Badge className={cn('text-xs', getStatusColor(status))}>`. But run status is rendered **uncoloured** (`variant="outline"`) in the compare picker (`comparison-view.tsx:113-115`) and in the filter chip (`runs-filters.tsx:250-251`) — the same value, two visual languages.

**(b) Quality flags** — `good | suspect | bad` (`$SRC/lib/validation/common.schema.ts:8`). **No colour mapping exists at all.** Rendered as bare text: `assays-tab.tsx:287`, `comparison-view.tsx:350` (`text-muted-foreground`), `analysis-tab.tsx:353-356`, `assay-entry-form.tsx:221-222`. **This is the biggest semantic-colour gap in the product** — quality is the central data-trust concept and it is invisible.

**(c) Curation action status** — `applied | reversed | failed` (`curation.schema.ts:14`). `statusVariant()` at `curation-panel.tsx:62-66`, token-only: `failed → destructive`, `reversed → secondary`, `applied`/other → `default`.

**(d) Ingestion job status** — open `string` (`ingestion.schema.ts:6`). **Two divergent mappers:** Data Library `StatusBadge` (`data-library-view.tsx:66-74`) does `completed → secondary`, `failed → destructive`, else `outline`; Upload view (`upload-view.tsx:76`) does `failed → destructive`, everything else `secondary`.

**(e) Access request status** — `pending | approved | declined` (`access-request.schema.ts:3`). `access-requests-view.tsx:47-55`, token-only: `approved → default`, `declined → outline`, `pending → secondary`. Note `declined → outline` while `failed → destructive` elsewhere, and `default` means "good" here but "neutral/applied" in curation.

**(f) Workspace / platform role** — `admin | scientist | technician | viewer` (`user.schema.ts:3`). **No badge, no colour** — muted capitalised text only (`nav-user.tsx:197, 209, 233`).

**(g) Everything else:**

| State | Treatment | file:line |
|---|---|---|
| Analysis run status | `<Badge variant="outline">{status}</Badge>` | `analysis-tab.tsx:346`; bare text at `recent-analyses.tsx:96` |
| Analysis metric stale / current | `<Badge variant="outline">Stale</Badge>` / `<span className="text-muted-foreground">Current</span>` | `analysis-tab.tsx:306, 310` |
| Mapping needs / confirmed | `<Badge variant="outline">Needs mapping</Badge>` / `<Badge variant="secondary"><CheckCircle2 className="size-3"/>Confirmed</Badge>` | `mapping-review-panel.tsx:262-267` |
| Metric review (detail) — **no `dark:` variants** | `border-amber-500 text-amber-600` "Needs Review" / `border-green-500 text-green-600` "Reviewed" | `metric-detail-panel.tsx:107, 113` |
| Metric review (list) — colourless | `<Badge variant="outline" className="text-xs">Unreviewed</Badge>` / `Inactive` | `metrics-list.tsx:137-144` |
| Mixed-units axis | `<Badge variant="outline" className="text-amber-700 dark:text-amber-300">mixed units</Badge>` | `plot-builder.tsx:112` |

**(h) The five hand-written "warning notice" recipes** (three subtly different amber recipes + one blue "info"):

| Where | Exact class string | file:line |
|---|---|---|
| Data tab overlay incomplete | `block rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-100` | `data-tab.tsx:207` |
| Assays tab incomplete | same + `mb-3` | `assays-tab.tsx:234` |
| Comparison warning card | `… dark:bg-amber-950 …` (no `/40`) | `comparison-view.tsx:241` |
| Mapping empty catalog | `… text-amber-900 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-200` | `mapping-review-panel.tsx:211` |
| Upload timezone warning | `mt-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-200` | `file-upload.tsx:318` |
| Alignment fallback (info, blue) | `rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-950 dark:border-blue-900 dark:bg-blue-950 dark:text-blue-100` | `comparison-view.tsx:879` |
| Archived-run banner | `flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950/40` | `archived-run-banner.tsx:51` |

**(i) Selection toolbar — the app's one "blue selection" state** (`selection-toolbar.tsx`): shell `sticky top-0 z-20 … bg-blue-50/90 backdrop-blur supports-[backdrop-filter]:bg-blue-50/70 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-800 rounded-lg` (`:35`); dot `w-2 h-2 bg-blue-500 rounded-full` (`:41`); count `text-sm font-medium text-blue-900 dark:text-blue-100` (`:42`); outline actions `border-blue-200 dark:border-blue-700 text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50`; the Archive action `border-red-200 dark:border-red-700 text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-900/50` (`:129`).

**Summary — token vs raw palette:**
- **Token-only** (rebrand-safe): curation status, ingestion status (both mappers), access requests, roles, analysis status/stale, mapping state, metrics list badges.
- **Raw Tailwind palette** (will survive a token rebrand and look wrong): run status (×2 copies), archived banner, all warning/info notices, mixed-units badge, metric review badges (which additionally lack `dark:` variants), upload banners and result panel, group header, selection toolbar.
---

## H. Existing design intent

Two very different bodies of intent exist: the **shipped app** (stock shadcn, whose UI problems are filed on GitHub) and three large **unimplemented proposal docs** for an "Artifact viewer / Artifact Studio" feature that would occupy the currently-placeholder `/reports` route. `grep -ri artifact backend/app frontend/src` returns **no hits** — none of it is built.

### H.1 The one explicit visual-design statement in the entire repo

`docs/artifact-studio.md:129-132`, verbatim:

> Artifact Studio should be a **calm, dense analytical workspace: a strong central canvas, a compact library rail, and contextual inspectors rather than nested cards**. It should **inherit the existing typography, sidebar, light/dark themes, ECharts behavior, table conventions, and keyboard patterns.**

Everything else written down is behavioural. There is no palette doc, no type scale doc, no spacing doc, no component spec, no wireframe, and no Figma reference anywhere in either repo.

### H.2 The most complete states + accessibility spec that exists

`docs/artifact-studio.md:281-297`, verbatim in full — **use this as the acceptance bar for the redesign**:

> - Loading uses **stable-size chart/table skeletons so layouts do not jump**.
> - A failed refresh shows the last success plus an error banner and retry; **it does not replace the canvas with a blank error state**.
> - **Partial collection failure isolates slots and summarizes failures at the top.**
> - No-data distinguishes "query matched zero rows" from "fields are unavailable" and "access was revoked."
> - Charts include a text summary, keyboard-accessible series controls, **patterns or labels where color is insufficient**, and an accessible data-table alternative.
> - Tables retain semantic headers and sort state. Wide tables may scroll horizontally.
> - **Every job status has text and icon treatment, not color alone.**
> - Focus returns to the invoking control after drawers/dialogs close; generation announcements use a **polite live region**.
> - Interactive targets meet **WCAG 2.2 AA** and minimum target-size requirements.
> - Canvas, rails, and tables support **200% zoom**. Mobile moves inspectors into sheets and keeps the primary Generate/Refresh action visible **without a fixed overlay**.

### H.3 `docs/v0-2-comparison-grid.md` — the compare-screen design contract (38 lines, quoted near-full)

> The comparison workspace exposes overlay and small-multiples views through the view toggle in the page toolbar. The URL state is `/analytics/compare?runs=<run_ids>` / `…&view=grid`. Overlay remains the default and renders all returned run/metric traces on a single chart. Grid mode reuses the same sparse `POST /api/runs/compare` response, renders **one run/metric panel per available metric**, **synchronizes y-axis extents per metric**, and **virtualizes rows** for the selected cohort. The run selector can discover every run in larger synthetic campaigns through server-side search and pagination, while the comparison contract intentionally **caps each selected cohort at 12 runs**. Grid chart instances are connected so **inside zoom, pan, and crosshair hover interactions stay synchronized across visible panels**.
>
> […] Confirm that the toolbar toggle **preserves selected runs and metrics**, overlay remains the default without `view=grid`, **grid panels remain legible**, **rows virtualize without layout jumps**, and **synchronized zoom/hover works across grid panels**.

Design takeaways: toolbar view toggle (overlay ⇄ grid), URL-as-state, small multiples with per-metric shared y-scale, row virtualisation, chart-group synchronisation, and an explicit **desktop + mobile** check.

### H.4 The three competing Artifact proposals

All three would replace `/reports`. None is implemented. Memory records the verdict "Claude base + grafts" (2026-08-23) but nothing was written down or built.

| Doc | Size | Character |
|---|---|---|
| `docs/artifact-viewer.md` | 62 KB / 802 lines | Proposal **A** — the lean plan. "**Nothing here is implemented**" (`:2-8`). **No builder at all** — artifacts are created by a "Save as artifact" action on run detail and compare, or by agents. |
| `docs/artifact-studio.md` | 74 KB / 1,197 lines | Proposal **B** — the maximal plan. Five-step builder, immutable versions, admin-only agent console with a policy simulator, full a11y spec. |
| `docs/fermplot-artifact-viewer-feature-spec.md` | 77 KB / 1,625 lines | Proposal **C** — ~95% backend/authorization; the only frontend section is §15 (`:1173-1276`, 104 lines). Three-pane builder. |

**Where they disagree** (`artifact-viewer.md:786-802` plus UI-level divergences):

| UI concern | A `artifact-viewer.md` | B `artifact-studio.md` | C `feature-spec.md` |
|---|---|---|---|
| Grouping noun | **Board** | **Collection** | **Collection** |
| Multi-artifact route | `/artifacts/[boardId]` | `/collections/[id]` | `/artifact-collections/[id]` |
| Templates route | `/templates` | `/artifact-templates` | `/artifact-templates` |
| Single artifact | `/artifacts/a/[id]` | `/artifacts/[id]` | `/artifacts/[id]` |
| Authoring | **No builder** | **Five-step builder** (Data → Transform → Artifact → Encode → Present) | **Three-pane builder** (Library/data · Definition · Preview) |
| Versioning in UI | none (mutable) | draft/published immutable + version menu + generation strip | immutable revisions + Revisions tab |
| Agent admin | `/settings/api-access`, **user-owned, self-service** | `/settings/agents`, **admin-only**, capabilities + budgets + policy simulator | `/settings/agents`, admin-only |
| Layout grid | dnd-kit, "same pattern as the home dashboard" | dnd-kit, **12-col**, desktop/tablet/mobile slot dimensions | **12-col responsive** |
| A11y depth | one sentence | full §5.7, WCAG 2.2 AA | 6 scattered lines |

**Shared, non-negotiable constraints across all three:**
- "Rendering stays where it is today: the frontend's ECharts option builders and ag-grid… **Nobody — human or agent — submits SQL, JavaScript, or raw ECharts options**" (`artifact-viewer.md:33-36`). Everything is **typed controls, never a code editor**.
- "**Add renderer adapters, not another chart or grid dependency**" (`artifact-studio.md:56`).
- "A chart may request semantic style tokens, but **never arbitrary CSS or ECharts callbacks**" (`feature-spec.md:272-282`).
- ECharts renderers stay **dynamically loaded** so the library chrome doesn't pull the chart bundle into every route (`artifact-studio.md:888-892`).
- `accessible_summary` is a **required first-class field of every artifact** (`artifact-studio.md:380-387`).

**The viewer's four stable regions** (`artifact-studio.md:178-193`) — a reusable pattern for any detail screen in fermPlot:
1. **Title bar** — name, type, draft/published state, freshness, last successful generation, Generate, version menu, overflow. "The default title bar **always states whether the user is viewing Live or a Pinned snapshot**."
2. **Canvas** — "**preserves zoom, sort, filter, selected series, and table position across non-structural refreshes**."
3. **Inspector** — Parameters / Appearance / Data / Lineage tabs. "**On narrow screens it becomes a bottom sheet; on desktop it is a resizable right rail.**"
4. **Generation strip** — collapsible history: queued / running / succeeded / failed / cancelled, trigger, input revision, duration, warnings, retry.

**Freshness vocabulary** (`feature-spec.md:1189-1198`, `artifact-studio.md:955-970`) — five badge states a designer must colour: `Fresh` · `Stale` · `Refreshing` · `Failed` · `Never generated`, plus an **orthogonal Live-vs-Pinned** axis. "A stale artifact remains viewable with its last successful materialization. 'Stale' means newer committed source data exists; **it never means the last result was silently modified**."

**Chart-styling conventions from proposal C's canonical spec JSON** (`feature-spec.md:213-268`) — worth adopting product-wide: per-channel axis `title` + `unit`; `presentation.legend.position: "bottom"`; **`missing_values: "gap"`** (gaps, never interpolation); `theme: "workspace"`; `interactions.zoom: "x"`, `brush: "x"`; drill-through `links: [{label: "Open run", route: "/runs/{run_id}"}]`; `accessibility.summary`.

**Error codes needing UI copy** (`feature-spec.md:886-899`): `agent_capability_denied` 403 · `not_found` 404 · `idempotency_conflict` 409 · `generation_in_progress` 409 · `event_cursor_expired` 410 · **`version_conflict` 412** (needs a save-conflict flow) · `output_budget_exceeded` 413 · `artifact_spec_invalid` 422 · `query_budget_exceeded` 422 · `data_connection_unavailable` 503.

### H.5 `next-run-plan.md` — **not** a design plan

`next-run-plan.md` (86 KB) is a ~30-commit **auth + deploy** run. Grep across it and `next-run-overview.html` returns **0 hits** for `shadcn`, `tailwind`, `chart`, `graph`, `palette`, `typography`, `font`, `color/colour`, `empty state`, `onboarding`. "theme" appears once, as the `ThemeProvider` component name.

The UI/UX statements it *does* contain, and which are now shipped, are still binding:

- **IA restructure** (`:157-158`, `:261-264`, `:724-739`) — the shell moved out of the root layout so `(auth)` renders chrome-free; the Toaster must stay a **sibling** of the shell.
- **Login card** (`:764-784`) — "a **centred card — logo, email, password, submit, inline error**". Generic failure copy: *"Email or password is incorrect"* — **never** distinguish unknown email from wrong password. 429 gets distinct copy. A 401 leaves field values intact. Open-redirect guard on `?next=`.
- **Run-detail `⋯` menu** (`:352-372`) — Rename… / Archive… gated on role, "**disabled with a tooltip** below scientist (rename) and below admin (archive); a 403 still gets a toast, because **the client gate is advisory**". "**Keep the word 'Archive' everywhere; nothing is hard-deleted.**"
- **Export bundle dialog** (`:420-444`) — "Hide the audit checkbox for non-admins **as a courtesy only** — the server already strips it, so this is UI honesty, not a control."
- ★ **A hard UI constraint / test trap** (`:391-396`, `:1220-1226`): "do **not** wrap any existing toolbar button in a `Tooltip`/`DropdownMenuTrigger`" — a test asserts `aria-label === textContent.trim()` and the `hidden sm:inline` label span. **Visible label and `aria-label` must stay byte-identical.** A redesign that adds tooltips to toolbar buttons will break the suite.

**`next-run-overview.html` as a de-facto style reference.** This standalone brief page uses a palette that matches **neither** the app nor the logo — a warm-paper editorial style (`:8-66`): `--bg #fbfaf8`, `--panel #ffffff`, `--panel-2 #f4f2ee`, `--ink #1b1a17`, `--ink-2 #55524b`, `--ink-3 #817c72`, `--rule #e2ded6`, **`--accent #7a4b12` (burnt umber)**, `--accent-soft #f3e7d5`, `--ok #2f6a45`/`#e2efe6`, `--warn #8a5a06`/`#f7ecd7`, `--stop #94331f`/`#f7e3de`; dark variants `--bg #14140f`, `--accent #e0a860`. Typography: system sans + system mono, no webfont; body 16px/1.6; `h1: clamp(1.9rem, 5vw, 2.9rem)` at `-0.02em`; **mono used for uppercase eyebrows/tags** at 0.66–0.72rem with 0.08–0.14em tracking. Layout `max-width: 62rem`, radii 6px cards / 4px chips / 3px small chips, one breakpoint at 34rem. Worth knowing this exists — it is a **fourth** palette in the fermPlot orbit.

### H.6 README design sections

`README.md:16-22` "Frontend Surface": "**Dashboard Layout**: Sidebar navigation, responsive layout, and dark mode support." `README.md:31-38` stack list. `frontend/README.md:5-15` names "**Icons: Tabler Icons and Lucide React**" — the two-icon-library split is **documented as intentional**. `frontend/README.md:164-174` "Key Features": "Collapsible sidebar navigation · Responsive design for mobile and desktop · Dark/light theme support with system detection".

### H.7 Contracts that constrain the UI

`docs/contracts/` holds eight locked decision files. Per `AGENTS.md:73-83`: "**Amend by appending a dated section — never edit an original decision.**"

**`metric-identity.md`** (Locked 2026-03-22)
- The stable public identifier is the metric **`code`**; `display_name` is descriptive and **is not the uniqueness key** (`:14-16`). Two metrics can legitimately share a display name — pickers, legends and compare chips need **qualifiers** (method, basis, wavelength, assay type) visible to disambiguate (`:20-26`).
- Workspace amendment (2026-07-17, `:34-51`): "**Ordinary workspace ingestion must never create or mutate a global `MeasurementType` from a private CSV header.**" An unknown column stays **unresolved** until a platform admin promotes a definition or **a technician confirms a mapping**. **This is the entire reason the Mappings tab exists, and why a run can legitimately show zero data.**
- "**Preserve original value and original unit alongside normalized value when conversion is applied**" (`:89`) — both must be surfaceable.

**`measurement-rw.md`** (Locked 2026-03-22)
- Canonical read surfaces (`:14-19`): run detail, comparison and export read **curated `Measurement`**; **quality review and rules debugging read `MeasurementNormalized`** — the Quality tab is the only surface reading a different layer.
- Action semantics (`:29-38`): `mark_invalid` mutates curated + records lineage; `remap_metric` updates the mapping and **reprocesses affected curated rows**; `add_deviation_note` is **ledger-only and does not mutate values** — the UI must not imply a note changes data.
- ★ (`:47-49`) "The only quality enum values are `good`, `suspect`, and `bad`." "**Interpolation is represented as a validation flag, not a quality enum.**" `questionable` is retired.
- ★ (`:53-56`) `validation_flags` are structured objects `{rule, severity, message, params}` with **`severity ∈ {info, warn, error}`** — three severity levels needing distinct treatment, and a measurement may carry several.

**`run-data.md`** (Locked 2026-05-08) — the run chart contract
- One run-level **`unified_time`** array, but ★ each variable has its **own sparse `times`/`values` pair** (`:12-17`): "**A variable is not required to have a value at every `unified_time` entry. This is intentional because uploaded bioprocess CSVs can contain variables sampled at different frequencies.**" The chart must render ragged, multi-frequency series natively and **never** index a variable by `unified_time`.
- Only `max_points` and `quality` are query params — **no time window** (`:19`). Any "zoom to window" is client-side only.

**`run-comparison.md`** (Locked 2026-05-13, amended 2026-08-23) — the compare contract
- ★ `run_ids` is required, deduplicated in request order, and **capped at 12 runs** (`:13`).
- ★ **`requested_unit` does not convert** (`:27-28`) — incompatible units emit `unsafe_conversion`. The unit control is a *compatibility assertion*, and the UI must not imply conversion.
- `compatibility_mode` defaults to `warn`; **`strict` returns HTTP 422** (`:29-30`) — a toggle whose failure mode is a hard error banner.
- `event_anchor` / `phase_filter`: runs lacking the anchor or phase are **retained as missing series** with `missing_anchor` / `missing_phase` warnings (`:19-26`).
- **`missing_series`** (`:39-40`) — run/metric pairs with no numeric measurements after filtering. A first-class UI region.
- ★ Closed **13-code warning vocabulary** (`:41-47`): `unit_mismatch`, `basis_mismatch`, `method_mismatch`, `missing_anchor`, `missing_phase`, `unsafe_conversion`, `legacy_metric_identity`, `series_downsampled`, `missing_absolute_timestamps`, `metadata_incomplete`, `missing_relative_time`, `non_numeric_skipped`, `no_curated_measurements`. Payload is `{code, message, detail}`. **Warning order is not contractual.**
- ★ Amendment (`:101-118`): "**Clients must treat the warning list as open-ended and render an unknown code without failing.**" The warnings UI needs a graceful unknown-code fallback.
- ★ (`:51-52`) "**Automatic unit conversion, interpolation, statistical tests, and claims of scientific comparability remain outside this endpoint's scope.**"
- `docs/contracts/fixtures/run-comparison-ui-state.json` pins expected UI behaviour, and **`fixtures/run-comparison-ui-screenshot.png` (105 KB) is a captured visual reference for the compare screen** — the only screenshot in the repo.

**`workspace-ownership.md`** (Locked 2026-07-17)
- "**Workspaces, not users or organizations, own private product data.** … **Metric definitions, metric revisions, units, platform roles, and system settings remain global reference records**" (`:10-14`) — the workspace switcher scopes everything *except* the metric/unit catalogue.
- ★ Role ladder (`:53-62`):

| Role | Minimum permission |
|---|---|
| **Viewer** | Workspace reads |
| **Technician** | Viewer plus upload, reprocess, mapping, event, phase, sample, and assay writes |
| **Scientist** | Technician plus analysis, materialization, curation, and reversal |
| **Workspace admin** | All workspace actions plus workspace audit list/export |
| **Platform admin** | Global catalog/settings/schema writes and global audit verification |

  "**Workspace roles never imply platform administration.**"
- ★ Request outcomes the UI must render (`:66-74`): `X-Workspace-ID` is the sole selector. Malformed UUID → **422**. Multiple memberships with no selection → **409 `workspace_context_required`** (⇒ a workspace-picker interstitial). Unknown / inactive / archived / quarantined / non-member workspace, and any hidden or mixed-workspace object → a **generic 404 — never leak existence**. Visible object without permission → **403**.
- `workspace-read-scopes.json`: 14 routes are guarded through a **parent object** (hidden parent 404s the child); 13 are **query-filtered** (a foreign row simply does not appear — an *empty list*, not an error). The UI must handle "404" and "silently absent" as the same underlying condition without leaking which.

**`workspace-writer-inventory.md`** — `PATCH /api/runs/{id}` = workspace **scientist**; `DELETE /api/runs/{id}` = workspace **admin**, archives via `status='archived'`, restoring is an ordinary PATCH back (`:78-84`). "**Archiving is deliberately a soft delete recorded in the audit chain rather than a hard delete**" (`:95-97`). "**Revocation is deactivation**" for memberships (`:128-130`).

**`workspace-route-permissions.json`** — 97 classified operations: `workspace_viewer` 27 · `platform_admin` 20 · `authenticated` 16 · `workspace_scientist` 12 · `public` 11 · `workspace_technician` 9 · `workspace_admin` 2. **Metric reads are `authenticated` (global catalog) while metric writes/review are `platform_admin`.**

### H.8 ★ An unresolved permission-UI contradiction the redesign must settle

Two precedents coexist:
- The contracts and `feature-spec.md:1268-1276` say: "**Do not hide the entire Artifact viewer from viewers; hide or disable only write actions they cannot perform**", and `next-run-plan.md:352-372` says gate menu items "**disabled with a tooltip**", because the client gate is advisory.
- But `components/app-sidebar.tsx:162-164` hides the admin nav entirely: "Shown only to platform admins: the API refuses everyone else anyway, and **a link that 403s is just a confusing link**."

**Pick one and apply it consistently** across viewer / technician / scientist / admin. This is a genuine design decision, currently unmade.

### H.9 Data-volume realities the design must survive

- The beta workspace holds **1,010 runs and ~6.25M measurements** spanning 2024-08 → 2026-08 — **21 pages** at the current page size of 50.
- Corpus (`docs/company-scale-synthetic-data.md:27-39`): 12 fictional programs, 5 sites, 4 scale bands, 24 months; six organism models (E. coli, CHO fed-batch mAb, Pichia methanol induction, S. cerevisiae, Bacillus, Penicillium). Run mix: 65% normal/golden-batch, 20% process-development variation, 10% underperforming, 5% sensor/process pathologies.
- Compare caps at **12 runs**; a 4-run × 29-metric absolute compare currently takes **~9.7 s server-side** and blocks the main thread ~1 s per render (issue #556).
- Comparison `max_points_per_series` 10–10,000 (default 1,000); run data uses `max_points` downsampling. **Truncation and downsampling must be visible in the UI.**

**Demo personas for design scenarios** (`docs/workspace-demo-runbook.md:193-201`): **Developer** (8 sandbox runs) · **Company Scientist** (12- or 1,000-run history) · **Workspace Administrator** (can switch between both). "Changing persona or workspace must return to a safe route, clear old filters and selected IDs, and prevent old responses from rendering. **`Legacy Quarantine` must never appear in list totals, facets, search, direct routes, or comparison.**"

### H.10 Open GitHub issues relevant to UI / UX / design

Origin `sophieships/fermplot-redesign`; 25 open issues total.

**Fresh agent-reported UI findings (filed 2026-08-24/25 — the live backlog):**

| # | Title | Labels |
|---|---|---|
| **560** | Runs table has no sort control; no in-UI way to find earliest/latest run across 21 pages | `priority:low`, `agent-reported`, `area:frontend` |
| **559** | Runs table renders UTC while run detail renders the run's local timezone for the same timestamp | `priority:medium`, `agent-reported`, `area:frontend` |
| **558** | Dashboard activity is keyed on `created_at`, so the rebased 2-year corpus still reads as one spike on load day | `priority:medium`, `agent-reported`, `area:backend`, `area:frontend` |
| **556** | Compare: 4 runs × 29 metrics absolute compare takes ~9.7 s server-side; render blocks main thread ~1 s per update | `priority:medium`, `agent-reported`, `area:backend`, `area:frontend`, `area:analytics` |
| **555** | Compare absolute mode: tick labels overlap at zoom boundaries; tooltip header lacks a UTC marker | `priority:low`, `agent-reported`, `area:frontend`, `area:analytics` |

Detail worth carrying into design:
- **#560** — AG Grid columns on `/runs` are not sortable (no `aria-sort`, header clicks inert) and there is no sort dropdown; default order is `created_at` desc. With 1,010 runs across two years, the only way to reach the oldest run is an exact-name search.
- **#559** — the same run shows `2025-02-03 04:00` (UTC) in the list and `2/2/2025, 8:00:48 PM` (America/Los_Angeles, the run's own `timezone`) in the header. **Neither surface labels its zone.**
- **#558** — a **design decision waiting on a person**: does the dashboard show *creation* activity, *run-start* history, or both? Options are (a) keep the card as an ingestion/creation view and add a run-start history view, (b) key runs on run start, (c) spread `created_at` ("least honest"). "Likely (a)."
- **#556** — an **interaction-model decision**: live-updating compare vs an explicit **Apply** button (the view currently fires two POSTs per change).
- **#555** — at sub-day zoom the day-boundary label collides with the adjacent hour tick (`20:00` / `Aug 25` overprinted); narrow small-multiple panels overprint `Aug 31` / `Sep`. Tooltip header reads `2026-08-31 09:34:13` with **no UTC/Z suffix**.

**Standing UI/UX issues:**

| # | Title | Labels |
|---|---|---|
| **463** | [Run] Make FermPlot true — multi-axis chart, real data, ⌘K, run-centric analysis, ownership | `type:feature`, `priority:high`, `area:{backend,frontend,analytics}` |
| **381** | web: visual/UX review of the offline-assay frontend (#181 PR3) | *(none)* |
| **346** | Comparison grid synchronization polish follow-ups | `area:frontend` |
| **485** | Frontend suite: curation-mapping-panels and the two perf specs fail nondeterministically under parallel load | `type:test`, `area:frontend` |
| **358** | [Workspace demo][Post-series] Run full company-corpus review | `type:review`, `priority:high`, `area:{frontend,analytics,ingestion}` |
| **424** | [Workspace demo] Track isolated personas and company-scale data | `type:feature`, `priority:high`, `area:{backend,frontend,data-model}` |

**#463 is the closest thing to a redesign brief that exists.** Its "Why users care" section, verbatim:

> - The core run chart puts DO %, pH, OD and temperature on one Y axis — **unreadable with real bioprocess data**. The legacy Dash app had **four assignable axes and SVG export**.
> - The first screen after login shows **fabricated people and numbers**; `/analytics` reads a static demo JSON.
> - **⌘K opens a "coming soon" box**; a run from last month cannot be analysed without re-finding its source file; runs cannot be renamed or removed; export is six list columns.

Most of it has shipped. Its acceptance line is a good design spec: "open a corpus run with ≥3 units → ≥3 named Y axes; dashboard numbers equal `/runs` totals; ⌘K finds a run by name; Analysis tab shows derived metrics with stale state; rename/archive/export work end-to-end **at 390 px and desktop**."

**#381 is the single most design-shaped open issue — an explicit, never-done visual/UX review:**

> - Run detail → **Assays tab**: sortable results table — spacing, empty state, long analyte/method text, sort affordances.
> - **Time-series chart overlay**: assay scatter points overlaid for analytes matching a continuous metric — **symbol size/colour vs the line series, legend clarity, tooltip**.
> - **Manual entry form** (`assay-entry-form.tsx`): field layout, validation error presentation, create-if-new-sample vs reuse flow, success/refresh feedback.
> - **Upload file-kind selector** (timeseries | assay) next to the timezone select — labeling and default.
>
> Done when: "A human has reviewed the above surfaces **at real data volumes**…"

**#346** raises a genuine design question: "**Revisit grid-mode missing-series feedback so sparse missing metrics remain discoverable without bringing back the full overlay table.**"

**Future feature issues with UI scope (Phase 6/7, unstarted):** #185 experiment grouping and campaign views (there is **no Experiments screen** today; the API is read-only) · #184 run export bundle (mostly shipped) · #183 equipment usage linkage · #182 instrument calibration · #188 change control · #187 approval workflows and e-signature hooks · #186 RBAC + "**role-management/admin UI**" · #383 journal Sample/AssayResult edits via CurationAction.

**Label taxonomy** (`gh label list`): `type:{feature,bug-fix,refactor,test,docs,deps,config,review}` · `priority:{critical,high,medium,low}` · `complexity:{1..5}` · `status:{ready,in-progress,blocked,review,done}` · `agent:{opus,sonnet,codex,human}` · `area:{backend,frontend,analytics,data-model,docs,ingestion}` · `wave:{0..7}` (wave 5 is "Comparison UI") · `risk:{contract,migration}` · plus `agent-ready`, `agent-reported`, **`needs-design` ("Sophie needs to spec first")**, `needs-human`, `security`, `tech-debt`, `enhancement`, `performance`.

★ **A `needs-design` label exists and currently zero open issues carry it.**

### H.11 Three questions waiting on a designer, not an engineer

1. **#558** — does the dashboard show *creation* activity or *run-start* history, or both?
2. **#556** — live-updating compare, or an explicit **Apply**?
3. **#381** — the never-done visual review of the assay surfaces at real data volumes.

Plus the whole Artifact surface: three competing plans, no implementation, and an unresolved naming conflict — **Board vs Collection**, `/templates` vs `/artifact-templates`, no-builder vs five-step vs three-pane.
---

## I. Inconsistencies and debt a redesign should fix

Ranked roughly by blast radius.

### I.1 The brand is absent from the product

Three unrelated palettes exist and none of them is the logo's: the **app** is achromatic shadcn `neutral`, the **marketing site** is Tailwind `stone` + `emerald-500`, the **logo** is aqua `#5CC6B1` + orange `#DD7733` + navy `#283749`. A fourth (`next-run-overview.html`'s burnt-umber editorial palette) exists in the repo root. The app and the marketing site do not even render the same typeface — the landing page loads Geist and then overrides `body` to Arial (`fermplot-landing-spa/src/app/globals.css:31`).

### I.2 Colour bypasses the token system in two ways

**(a) Hex literals — 65 colour hex literals across 5 files, and every one is in the chart layer.**

| File | Colour hex literals |
|---|---|
| `features/comparison/lib/comparison-chart-options.ts` | **30** (20 palette + 10 chrome, `:10-32, 202-203, 245-246, 252`) |
| `components/charts/run-time-series-layout.ts` | **20** (`:113-135`) |
| `components/charts/run-time-series-option.ts` | **8** (`:122-123, 175-176`) |
| `components/dashboard/usage-chart.tsx` | **6** (`:46-47, 101-102`) |
| `components/charts/export-run-chart.ts` | **1** (`#ffffff`, `:55`) |
| **Total** | **65** |

(The naive regex `#[0-9a-fA-F]{3,8}` returns 80 hits; 15 are GitHub issue references in comments.) **No `.tsx` UI component uses a hex colour** — everything outside the chart layer goes through Tailwind classes or tokens. So the fix is bounded: rewire five files.

**(b) Tailwind literal colour utilities — 219 matches across 15 files.**

By family: **blue 55 · green 53 · amber 50 · gray 23 · red 22 · slate 8 · orange 8**. By utility: `text-` 117 · `bg-` 72 · `border-` 30.

| File | Count |
|---|---|
| `features/upload/components/file-upload.tsx` | **49** |
| `features/runs/components/selection-toolbar.tsx` | **42** |
| `features/runs/lib/run-utils.ts` | **28** |
| `app/(dashboard)/runs/[id]/page.tsx` | **28** |
| `features/runs/components/group-header-renderer.tsx` | **15** |
| `features/comparison/comparison-view.tsx` | 12 |
| `features/upload/upload-view.tsx` | 8 |
| `features/runs/components/archived-run-banner.tsx` | 8 |
| `features/runs/components/mapping-review-panel.tsx` | 6 |
| `features/runs/components/data-tab.tsx` | 6 |
| `features/runs/components/assays-tab.tsx` | 6 |
| `features/data-library/components/metric-detail-panel.tsx` | 4 |
| `features/runs/components/runs-filters.tsx` | 3 |
| `features/runs/runs-view-error-boundary.tsx` | 2 |
| `features/runs/components/plot-builder.tsx` | 2 |

**Consequence:** a token-level rebrand will change buttons, cards, inputs and the sidebar — and leave every status badge, every warning banner, the whole upload success panel, the selection toolbar, the run-group headers, and all three chart palettes untouched and clashing.

### I.3 Missing semantic colour tokens

There is no `--success`, `--warning`, or `--info`. `--destructive` is the only chromatic semantic token. Consequences:

- The **five hand-written amber "warning notice" recipes** with three subtly different class strings (§G.13h) — they differ in `dark:bg-amber-950` vs `/30` vs `/40`, and in `text-amber-900` vs `text-amber-950`.
- **`Badge` has 4 stock variants doing the work of ~25 status meanings** across 6 enums.
- `metric-detail-panel.tsx:107, 113` uses `border-amber-500 text-amber-600` / `border-green-500 text-green-600` with **no `dark:` variants at all** — those two badges are broken in dark mode.

### I.4 Duplicated logic and near-duplicate components

| Duplication | Where |
|---|---|
| **`getStatusColor` exists twice, byte-identical** | `features/runs/lib/run-utils.ts:3-23` and `app/(dashboard)/runs/[id]/page.tsx:76-97`. `run-utils.ts:13-15` carries a comment recording that the two copies **had already drifted once** (archived/draft were grey in one and amber in the other). |
| **Two divergent ingestion-status mappers** | `data-library-view.tsx:66-74` (`completed → secondary`, `failed → destructive`, else `outline`) vs `upload-view.tsx:76` (`failed → destructive`, else `secondary`) |
| **Two upload success/failure banner recipes** | `upload-view.tsx:123-124` and `file-upload.tsx:429-430` |
| **Four identical `ComingSoon` wrappers** | `equipment` / `projects` / `reports` / `team` views — could be data |
| **Five hand-built empty states, no primitive** | `runs-empty-state` · `run-data-empty-state` · `metrics-empty-state` · `comparison-empty-result` · `coming-soon` |
| **Three hand-built skeletons, no primitive** | `runs-skeleton` · `metrics-skeleton` · `upload-view-skeleton` |
| **Two error boundaries** | `error-boundary.tsx` (82 LOC, **dead code — imported nowhere**) and `feature-error-boundary.tsx` |
| **Two breadcrumb systems** | `ui/breadcrumb.tsx` (in-page, run detail) vs `pageTitleFromPathname` + `breadcrumb-title-provider` (header trail), kept in sync by hand |
| **Two theme toggles** | header cycle + Settings 3-up picker |

### I.5 Two tabular systems — 1 AG Grid surface vs 9 shadcn Table surfaces

AG Grid (Balham, **zero `withParams` overrides**, not wired to any OKLCH token, vestigial `ag-theme-balham` class with no matching CSS) renders exactly one surface: the runs library. Nine other surfaces use the shadcn `<Table>`. They have different header heights, type ramps, hover and border colours. Plus three hand-rolled `<ul>` "table-like" lists (analysis history, recent uploads, recent activity), and **three pagination idioms**: the shared `TablePagination`, bespoke Previous/Next in the assays tab and the compare run picker, and none at all elsewhere.

**And the AG Grid surface has no sorting** — `defaultColDef` is `sortable: false, filter: false` (`runs-table.tsx:274-282`), so on a 1,010-run / 21-page workspace there is no ordering affordance at all (issue #560).

### I.6 Page-header chaos

**There is no `PageHeader` component.** Six different treatments (§B.4), and the Dashboard's title is an `<h2>` with **no `<h1>` on the page**. Meanwhile the shell already renders a title in the top bar, so most pages show their name twice.

### I.7 Loading and error states are four idioms deep

**There is not a single `loading.tsx` anywhere in `app/`.** Every loading state is in-component, in one of four styles:

1. shadcn `Skeleton` (~99 usages) — the intended pattern
2. raw `animate-pulse bg-muted` divs — `analytics/page.tsx:10-14`
3. hand-rolled `animate-spin` circles — `comparison-view.tsx:873, 966`
4. **bare text** — "Loading dashboard…" (`page.tsx:51`), "Loading…" (`access-requests-view.tsx:154`), "Loading..." (`compare/page.tsx:8`)

**Blank-screen loading** on four surfaces: all five auth pages use `Suspense fallback={null}`; `access-requests-view.tsx:82` returns an empty `<PageContainer />`; `metrics-page.tsx:124-136` leaves the whole right pane empty.

**Errors:** only **one** route-scoped `error.tsx` exists (analytics) — every other surface falls back to the root `app/error.tsx`, which renders **outside the sidebar shell**. `app/global-error.tsx` renders outside `ThemeProvider` and outside the Card system, so it is unstyled-by-token in dark mode. The curation panel's error state is a plain red `<p>` with no retry; the run-detail retry is an **unstyled text `<button>`**. Retry labels are inconsistent: **Try Again** / **Try again** / **Retry** all appear. And `app/error.tsx:35` claims "Our team has been notified" — nothing is reported (`error-boundary.tsx:36` `TODO: Integrate with error tracking service`).

### I.8 Raw HTML controls where a primitive should exist

The missing shadcn primitives (§D.1) show up as raw DOM:

| Raw control | Where | Should be |
|---|---|---|
| `<textarea>` ×2 | `metric-form.tsx:192`, `request-access-form.tsx:130` | `Textarea` |
| `<select>` ×2 | `file-upload.tsx:265, 288` (File Kind, Data Timezone) | `Select` |
| `<button>` with `hover:scale-105` | `file-upload.tsx:328` | `Button` |
| `<input type="checkbox">` | `comparison-view.tsx:105` (run picker rows) | `Checkbox` |
| `window.confirm()` | `metrics-page.tsx:94` (metric delete) | `AlertDialog` |
| hand-rolled progress bar | `file-upload.tsx:344-354` — and it **only ever reads 0% then 100%** | `Progress` |
| hand-rolled CSS bars | `facet-breakdown.tsx:40-47` | a chart or a `Progress` |
| hand-rolled green/red panels | `file-upload.tsx:358-413` | `Alert` |
| hand-built command palette | `search-modal.tsx` (426 LOC) | `Command` |

`features/upload/components/file-upload.tsx` concentrates most of this — **it is the least design-system-conformant surface in the app** (49 raw colour utilities, 2 raw selects, 1 raw button, `text-lg font-medium` headings instead of Card primitives).

### I.9 Dialog vs Sheet vs drawer

`Dialog` is used in **12** places; `Sheet` in only **2** (the mobile sidebar and the plot builder). There is no `Drawer`/vaul. Consequence: **the Compare right rail (a 360px sticky `aside` with the run picker, metric picker and context controls) simply stacks on mobile** rather than becoming a Sheet — the biggest responsive gap in the app. The PlotBuilder is the only component that does the mobile-Sheet transition correctly, and it should be the template.

### I.10 Icon-set split

42 files import Tabler (51 distinct icons), 15 import lucide (15 icons) — while `components.json` declares `"iconLibrary": "lucide"`, so every future `shadcn add` pulls the minority set. The split is mostly clean (lucide inside `components/ui/`, Tabler in product code) but **6 files genuinely mix them**, and the two sets draw the same concepts differently: refresh, check, chevrons, close, alert, home and arrows all exist in both, in different styles, sometimes on the same screen.

### I.11 Undefined and orphaned values

- **`--header-height` is never defined.** `site-header.tsx:59` uses `h-(--header-height)` twice; `grep -rn "header-height" src/` returns only those two lines. The header's height is accidental (~52px from `py-2` + content), and its `transition-[width,height]` plus the collapsed-state height rule are inert.
- **`shadow-[0_0_0_1px_hsl(var(--sidebar-border))]`** (`ui/sidebar.tsx:150`) wraps an `oklch()` value in `hsl()` — invalid. The variant is unused, so it does not render today.
- **`localStorage['runs_density']`** (comfortable 38px / compact 28px) is read and honoured but **no UI anywhere sets it**.
- The dashboard **`WIDGET_REGISTRY` titles drift from the rendered card titles** — the registry says "Key Metrics" / "System Usage" while the cards say "Activity, last 14 days" / "Recent activity". Only the error boundary uses the registry title.
- **`components/error-boundary.tsx`** (82 LOC) is exported and imported nowhere.

### I.12 Spacing, radius and scale drift

- **Bare `rounded`** (Tailwind's 4px default, outside the token scale) appears 15 times.
- `Card` is `rounded-xl` (14px) while Button/Input/Badge are `rounded-md` (8px) and `TabsList` is `rounded-lg` (10px) — three radii on one screen with no stated hierarchy.
- `PageContainer` is missing from `comparison-view.tsx` (which hand-rolls `px-4 py-4 lg:px-6 2xl:px-8` — note `py-4` vs the standard `py-6`) and from all four `ComingSoon` pages (which use `p-8`).
- `analytics/error.tsx` is the **only** surviving `container mx-auto`.
- **No content max-width at any breakpoint** — on a 2560px display the runs table and comparison charts run edge to edge, and `SidebarInset` deliberately drops its margin and rounding at `2xl`.

### I.13 Copy and label drift

- Title Case ("Quick Actions", "Upload Data", "Key Metrics") sits beside sentence case ("Recent activity", "Run breakdown", "Data sources") in the same grid.
- Metric category labels are plural in `lib/category-helpers.ts` ("Process Variables") and singular in `metric-detail-panel.tsx:20` ("Process Variable").
- Retry labels: **Try Again** / **Try again** / **Retry**.
- `site-header.tsx:29-31` documents having to hand-match sidebar labels to the header's title-casing so "Access Requests" agrees in both places — a class of drift a shared nav model would remove.

### I.14 Data-legibility gaps

- **`tabular-nums` is used in only 3 places** and on none of the actual data tables — not the runs grid, not durations, not measurement values, not analysis results, not comparison stats, not the KPI tiles. For a product whose content is columns of numbers, this is the single cheapest legibility win available.
- **Quality (`good`/`suspect`/`bad`) has no visual encoding whatsoever** — bare text everywhere. Quality is the central data-trust concept in the product and it is currently invisible.
- **Workspace roles have no badge or colour** — muted capitalised text only.
- **Timezone drift** (#559): the runs table renders UTC and run detail renders the run's local timezone for the same timestamp, and **neither labels its zone**.

### I.15 Accessibility gaps

- Only **7 live regions** (`aria-live` / `role="status"` / `<output>`) app-wide.
- Icon-only remove buttons in `alternative-names-editor.tsx:60-69` and `sub-metrics-editor.tsx` carry **no `aria-label`**.
- The runs table is entirely unsortable, so keyboard users have no ordering affordance (#560).
- The assays table hides Method / Dilution / Created below `md` with **no way to reach them**.
- The run-detail `TabsList` scrolls horizontally rather than wrapping — 7 tabs on a 390px screen.
- ★ **A test constrains the design**: `next-run-plan.md:391-396, 1220-1226` — a test asserts `aria-label === textContent.trim()` on toolbar buttons and forbids wrapping them in a `Tooltip` or `DropdownMenuTrigger`. Visible label and `aria-label` must stay byte-identical.

---

## J. Domain glossary

One line each, from the contracts and `backend/app/models/domain.py` (2,289 lines). Frontend Zod mirrors live in `frontend/src/lib/validation/`.

### J.1 Concepts

| Term | Definition | Ref |
|---|---|---|
| **Run** | "Central entity for a single bioprocess execution" — one fermentation run with its data; optionally belongs to an Experiment. | `domain.py:1453-1455` |
| **Experiment** | "High-level container for related runs (**optional** grouping)". Read-only in the API today — create/assign is unimplemented (#185). | `domain.py:1403`; `docs/api-inventory.md:32` |
| **Project** | **Not a domain object.** `/projects` is a flag-gated Coming Soon page with no model, no API, no client. **Experiment is the real grouping concept** — do not design a Projects hierarchy. | `app/(dashboard)/projects/page.tsx` |
| **Measurement** (curated) | "Core time-series measurement data with flexible value types and rich metadata" — the **public source of truth** read by run detail, comparison and export. | `domain.py:798`; `measurement-rw.md:14-19` |
| **Measurement (raw)** | "Raw parsed measurement data before metric resolution." | `domain.py:1854` |
| **Measurement (normalized)** | "Normalized measurement data with resolved metrics and validation" — authoritative for rule output; read by **quality review and rules debugging only**. | `domain.py:1909`; `measurement-rw.md:60` |
| **Metric** (`MeasurementType`) | "Standardized measurement types for bioprocess data validation and organization." One mutable row; **identity is `code`**, not `display_name`; carries qualifiers (method / basis / wavelength / assay type), `default_unit_id`, `valid_range_min/max`, `quality_rules`, `alternative_names`, `is_timeseries`, `measurement_category`, `is_active`, `is_reviewed`, `analysis_role`, `current_version`. | `domain.py:165-262`; `metric-identity.md:14-16` |
| **Metric revision** | "Historical snapshot of a metric definition before a mutable edit" — powers `/api/metrics/{code}/history`. | `domain.py:277` |
| **Sub-metric** | A child metric under a parent with a display priority: "Enables hierarchical organization of metrics (e.g. 'Biomass' contains 'OD600', 'Dry Cell Weight', 'Viable Cell Count'). **Used for grouping related metrics in the UI.**" Shape `{code, display_name, priority}`. | `domain.py:684-697`; `metrics.schema.ts:16-20` |
| **Alternative name** | A JSONB list of synonyms on a metric "for fuzzy matching" during CSV column resolution; GIN-indexed. | `domain.py:192, 230-234, 250` |
| **Unit** | "Measurement units with conversion factors and hierarchical relationships" — `{symbol (unique), name, unit_type, conversion_factor, conversion_offset, base_unit_id}`; offset-aware (°C↔°F). **Global, not workspace-owned.** Units arrive from CSV headers, so `°C` may be stored as `C` and two columns for the same quantity can disagree; `lib/units.ts` normalises for **display only**. | `domain.py:91-146`; `lib/units.ts:1-14` |
| **Quality flag** | The locked 3-value trust indicator on a measurement or assay row. **Distinct from `validation_flags`.** | see J.2 |
| **Validation flag** | A structured rule result `{rule, severity, message, params}` with `severity ∈ {info, warn, error}`. **Interpolation is represented here, not as a quality value.** | `measurement-rw.md:48, 53-56` |
| **Curation action** | "Ledger entry for curated measurement corrections" — records intent, `before_state`/`after_state`, `affected_measurement_ids`, `selection_query`, and reversal lineage. | `domain.py:973`; `curation.schema.ts:16-30` |
| **Data source** | "Tracks data origins for a run (CSV uploads, API imports, historian, LIMS)"; SHA-256 checksum, unique per `(run_id, checksum)`. | `domain.py:1670-1684` |
| **Uploaded file** | "File upload tracking and metadata storage for bioprocess CSV files." | `domain.py:719` |
| **Ingestion job** | "Tracks a single ingestion pipeline execution for a data source" — carries `status`, `current_step`, `step_details` (per-step status/timing/row counts), error fields, `job_attempt`, `actor`. | `domain.py:1737-1756` |
| **Metric mapping** | "Persisted column-to-metric resolution for a data source" — the object behind the run-detail **Mappings** tab; carries resolver method, confidence, candidates and a confirmation state. | `domain.py:1799` |
| **Analysis run** | "Persisted execution record for reproducible analysis results" — inputs, parameters, quality filters, structured warnings, selected variables, method version, result payloads. | `domain.py:1141` |
| **Analysis result** | "Persisted output from one analysis calculation." | `domain.py:1220` |
| **Derived metric** | "Versioned scalar or structured metric materialized from analysis results" — with lineage-hash freshness (hence the **Stale** badge), its own unit, and warnings under `value_json.warnings`. | `domain.py:1267` |
| **Run event** | "Time-stamped events within a run (inoculation, induction, harvest, etc.)" — also the anchors for `event_anchor` comparison alignment. | `domain.py:1559` |
| **Process phase** | "Run interval anchored by events, timestamps, or relative time" — the basis of `phase_filter`. | `domain.py:1600` |
| **Sample** | "Offline or at-line sample collected during a run" — a physical aliquot with `sample_code`, time provenance, optional `run_event_id` anchor and `phase_label`. | `domain.py:2017-2042` |
| **Assay result** | "Offline assay result linked to a sample and metric identity" — one measured output per sample, with `method`, `preparation`, `dilution_factor`, `quality`, `validation_flags`, and optional materialization into the curated surface. | `domain.py:2084-2112` |
| **Equipment** | **Not modeled.** No table, no API. `/equipment` is a flag-gated Coming Soon page; calibration + usage linkage are open issues #182/#183. | `app/(dashboard)/equipment/page.tsx` |
| **Workspace** | "Authorization and data-ownership boundary for private product records." | `domain.py:316` |
| **Workspace membership** | "Workspace role assigned to exactly one human or service principal"; independently active/inactive. **Revocation is deactivation, not deletion.** | `domain.py:499-513`; `workspace-writer-inventory.md:128-130` |
| **Service principal** | "Non-human actor used for API-key authentication and automation." | `domain.py:438` |
| **Access request** | "A sign-up request awaiting a platform administrator's decision. The public request form writes one of these; approving it creates the account… **Declined and approved rows are kept**, so a person may apply again and the history stays readable." | `domain.py:574-589` |
| **Invite** | Not a table — a token flow: `POST /api/users/{id}/invite` (platform admin) → `GET /api/auth/invite` → `POST /api/auth/accept-invite` (public), landing on `(auth)/invite/accept`. | `workspace-route-permissions.json` |
| **User session** | "One browser session's refresh-token family, so a stolen token can be noticed." Rotation-based; presenting a rotated-away `jti` revokes the whole family. | `domain.py:627-651` |
| **Audit log** | "Append-only audit log for security and compliance tracking" — hash-chained. | `domain.py:1347` |
| **Artifact** | **Proposed only, zero implementation.** Three competing definitions — (A) `kind + spec + query + materialised snapshot` grouped into **boards**; (B) "a versioned, declarative recipe for a chart, table, metric, or narrative block" whose immutable result is a **materialization**, arranged into **collections**; (C) a validated declarative spec compiled to ECharts/AG-Grid/KPI/text render models with immutable **revisions**. | §H.4 |

### J.2 Exact enum values — for badge and status colour mapping

**Quality — 3 values, locked.** `good | suspect | bad`
`measurement-rw.md:47` · DB CHECKs `domain.py:893, 1944, 2117` · `frontend/src/lib/validation/common.schema.ts:8`.
★ `questionable` is **retired**. ★ Interpolation is a **validation flag**, not a quality value. ★ **There is currently no quality colour mapping in the frontend at all.**

**Validation-flag severity — 3 values.** `info | warn | error` — `measurement-rw.md:55`.

**Run status — 7 values.** `pending | running | completed | failed | aborted | draft | archived`
`frontend/src/features/runs/types/index.ts:1-18` · DB `domain.py:1541` (`server_default="draft"`, **no CHECK constraint**).
- **PATCH-settable subset — 3 values:** `draft | running | completed` (`runs.schema.ts:98`). `archived` is deliberately excluded — archiving is the admin-gated `DELETE`, restoring is a `PATCH` back.
- **Display sort order:** `STATUS_ORDER = ['running','completed','failed','aborted','pending']` (`grouping.ts:90`); `draft` and `archived` fall through to a 999 sort key.
- Existing colour map: see §G.13a.

**Curation action type — 7 values.** `mark_invalid | mark_suspect | restore_quality | add_deviation_note | edit_value | remap_metric | reverse_action`
DB CHECK `domain.py:1002-1013` · `curation.schema.ts:4-12`. UI label transform is `actionType.replaceAll('_', ' ')` (`curation-panel.tsx:58-60`).

**Curation action status — 3 values.** `applied | reversed | failed` — DB CHECK `domain.py:1015` · `curation.schema.ts:14`.

**Measurement category — 4 values.** `process_variable | offline_assay | calculated | derived`
`metrics.schema.ts:9-14`. Display labels + order (`category-helpers.ts:3-15`): "Process Variables" · "Offline Assays" · "Calculated" · "Derived", plus an `uncategorized` bucket.

**Metric data type — 4 values.** `numeric | text | binary | json` — DB CHECK `domain.py:227`.

**Metric analysis role — 4 values.** `biomass | product | substrate | peak` — `domain.py:262`.

**Mapping resolution method — 6 values.** `exact | fuzzy | auto_created | manual | fallback | unresolved` — `metric-mappings.schema.ts:4-11`.
**Mapping confirmation filter — 3 values.** `all | confirmed | unconfirmed` — `metric-mappings.schema.ts:13`.

**Access request status — 3 values.** `pending | approved | declined` — DB CHECK `domain.py:597` · `access-request.schema.ts:3`. Rendered as **tabs** (`access-requests-view.tsx:35`).

**Uploaded-file status — 3 values.** `processing | completed | failed` — DB CHECK `domain.py:772`.

**Ingestion job status — 5 values.** `pending | running | completed | failed | superseded` — `domain.py:1743`, default `pending` (`:1774`). No CHECK constraint.
**Ingestion pipeline steps — 5 values.** `intake | parse | normalize | validate | curate` — `domain.py:1744`.

**Analysis run / corpus load status — 4 values.** `pending | running | completed | failed` — DB CHECK `domain.py:2183, 2232`.

**Workspace status — 3 values.** `active | archived | quarantined` — DB CHECK `domain.py:331`; `workspace-ownership.md:126`.

**Experiment status filter — 2 values.** `active | archived` — `experiments.schema.ts:35`.

★ **Workspace roles — 4 exact names, the ladder.** `viewer < technician < scientist < admin`
`workspace-ownership.md:49-51`: "The deterministic built-in role names are `admin`, `scientist`, `technician`, and `viewer`." · `frontend/src/lib/validation/user.schema.ts:3` · client mirror `features/runs/lib/workspace-role.ts:10-15` (`WORKSPACE_ROLE_LEVEL = { viewer: 0, technician: 1, scientist: 2, admin: 3 }`) · backend `authorization.py:19-24`.
Route-permission tokens actually used: `public`, `authenticated`, `workspace_viewer`, `workspace_technician`, `workspace_scientist`, `workspace_admin`, `platform_admin`.
**Principal type — 2 values.** `user | service` — `auth.schema.ts:13`.
★ The client role gate is **advisory only** — `workspace-role.ts:41` "Advisory, never a control: the server decides, and a 403 still has to reach a toast."

**Comparison controls.**
`alignment: relative | absolute` · `compatibility_mode: warn | strict` · `x_field: time_hours | ts_utc` — `runs.schema.ts:165-166, 199`.

**Comparison warning codes — 13 values (closed set, but render unknown gracefully).**
`unit_mismatch | basis_mismatch | method_mismatch | missing_anchor | missing_phase | unsafe_conversion | legacy_metric_identity | series_downsampled | missing_absolute_timestamps | metadata_incomplete | missing_relative_time | non_numeric_skipped | no_curated_measurements`
`runs.schema.ts:168-182`; contract `run-comparison.md:41-47, 107`.

**Audit action — 7 values.** `create | update | delete | review | upload | ingest | verify` — `domain.py:54-63`.
**Audit target type — 16 values.** `access_request | assay_result | curation_action | data_source | derived_metric | ingestion_job | measurement | metric | metric_quality_rules | metric_mapping | process_phase | run | run_event | sample | upload | user` — `domain.py:66-88`.

**Session revocation reason — 4 values.** `logout | reuse_detected | password_changed | deactivated` — `domain.py:645-647`.

**File kind (upload) — 2 values.** `timeseries | assay` — `file-upload.schema.ts:4`.
**Data source type — 4 values.** `csv_upload | api_import | historian | lims` — `domain.py:1677`.
**Sample time source — 4 / source type — 3.** `manual | export | lims | unknown` (`domain.py:2036`) / `manual | lims | csv_upload` (`:2037`).

**UI-only enums.** `GroupingOption: experiment | status | none` · `ExportOptions.format: csv | json` — `features/runs/types/index.ts:80, 83`.

**Run facet fields — 11 (the discovery vocabulary).**
`program | site | scale_l | organism | product | model_key | operation_mode | anomaly_profile | campaign | seed | tags`
`runs.schema.ts:147-159`. Each returns `{buckets: [{value, count}] (max 50), missing_count}`. These are also the fields the ⌘K palette deep-links into.

### J.3 Display conventions the UI already encodes

| Convention | Value | Ref |
|---|---|---|
| Dimensionless unit symbol | **`—`** (em dash) — deliberately different from the `--` used for missing data, "a dimensionless metric — pH, an optical density, a ratio — has no unit by nature, and rendering that identically to 'we do not know' made the two indistinguishable" | `lib/units.ts:29-36` |
| Dimensionless tooltip | "Dimensionless — this metric carries no unit" | `lib/units.ts:39` |
| Missing value | `--` (two hyphens) | throughout |
| Unit display normalisation | `C`/`degC`/`celsius` → `°C`; `*` → `·` (e.g. `mmol/L*hr` → `mmol/L·hr`). Everything else is shown exactly as uploaded. | `lib/units.ts:17-50` |
| Series / metric label | `formatMetricLabel(display_name, unit)` → `"Name (unit)"`, with duplicate-unit stripping | `lib/units.ts:85-107` |
| Date format (runs table) | `YYYY-MM-DD HH:mm` (UTC, unlabelled) | `runs-table.tsx:74-77` |
| Duration format | `<1h` → 2dp `h`; `<24h` → 1dp `h`; else `{d} d {h} h` | `runs-table.tsx:90-99` |
| Nav badge cap | `99+` | `nav-main.tsx:29-33` |
| Onboarding steps (shared by the runs empty state and the Help dialog) | 1. "Upload a CSV export from your bioreactor" 2. "Review detected variables and mappings" 3. "Plot, compare and analyze" | `lib/onboarding.ts:7-11` |
---

## K. Packaging notes for Claude Design

### K.1 What ships with this report

```
reports/
├── fermplot-design-foundations.md   ← this file
├── src/                             verbatim source copies
│   ├── globals.css                  THE token layer — the one file a rebrand rewrites
│   ├── components.json              shadcn config (new-york / neutral / cssVariables / lucide)
│   ├── root-layout.tsx              fonts + provider stack
│   ├── dashboard-layout.tsx         → WorkspaceAppShell
│   ├── auth-layout.tsx              the centred 384px auth column
│   ├── workspace-app-shell.tsx      shell composition + the 5 workspace status screens
│   ├── app-sidebar.tsx              the nav data structure (labels, order, icons, flags)
│   ├── nav-main.tsx                 primary nav group + collapsible sub-items + badge
│   ├── nav-data.tsx                 the "Data" nav group
│   ├── nav-user.tsx                 identity chip + workspace switcher dropdown
│   ├── site-header.tsx              top bar + pageTitleFromPathname
│   ├── ui-sidebar.tsx               the 672-line sidebar primitive (widths, cva, inset)
│   ├── ui-button.tsx                6 variants × 4 sizes — the interaction language
│   ├── ui-badge.tsx                 4 variants doing the work of ~25 status meanings
│   ├── ui-card.tsx                  the universal container
│   ├── ui-table.tsx                 the shadcn table used by 9 surfaces
│   ├── runs-table-aggrid.tsx        the 1 AG Grid surface + all 9 column defs
│   ├── run-utils-status-colors.ts   the run-status → Tailwind class map (one of two copies)
│   ├── run-time-series-layout.ts    SERIES_COLORS palettes + the multi-axis layout engine
│   ├── run-time-series-option.ts    run chart ECharts option builder
│   ├── run-time-series-options.ts   series + assay-overlay builders
│   ├── run-time-series-chart.tsx    the chart component (theme wiring)
│   ├── comparison-chart-options.ts  the second, different palette + compare option builder
│   ├── usage-chart.tsx              the third palette (dashboard bars)
│   ├── theme-provider.tsx           next-themes pass-through
│   └── theme-toggle.tsx             the header cycle + the Settings 3-up picker
└── brand/
    ├── fermplot_logo.png            2513×2871 — the ONLY brand mark; no SVG exists anywhere
    ├── apple-touch-icon.png         180×180
    ├── landing-og.png               1200×630 social card
    ├── fermPlot_graph.png           marketing screenshot of the plotting surface
    ├── fermPlot_dashboard.png       marketing screenshot of the table + plot
    └── user-avatar.svg              placeholder avatar
```

### K.2 The design-system payload, distilled

Paste this as the "design system" input:

```
BRAND
  name          fermPlot   (lowercase f, capital P — never "Fermplot" or "FERMPLOT")
  tagline       "bioprocess data, plotted"
  mark          teal fermenter vessel with scattered data-point circles
  logo colours  #5CC6B1 aqua (primary) · #58BEB6 teal · #6DCB94 spring green
                #4BA492 deep teal · #DD7733 orange accent · #283749 ink navy
                #959CA5 slate line

TYPE
  sans          Geist (variable, next/font/google)
  mono          Geist Mono (variable)
  weights used  400 / 500 / 600 / 700
  scale         10 · 11 · 12 · 14 · 16 · 18 · 20 · 24 · 30 · 60 px
  body default  14px (text-sm) — 190 usages, the app's true body size
  caption       12px (text-xs) — 88 usages
  page title    24px semibold (most) or 30px bold (dashboard/analytics) — INCONSISTENT

CURRENT TOKENS (shadcn new-york / neutral, unmodified — see §A.2/A.3 for full tables)
  radius        10px base → sm 6 / md 8 / lg 10 / xl 14
  surfaces      light: bg #FFFFFF, fg #0A0A0A, muted #F5F5F5, border #EBEBEB
                dark:  bg #0A0A0A, fg #FAFAFA, card #1A1A1A, border rgba(255,255,255,.10)
  primary       near-black #1A1A1A (light) / near-white #EBEBEB (dark)  — NO BRAND COLOUR
  destructive   #E7000B (light) / #FF6467 (dark)   — the ONLY semantic colour token
  success/warn/info  DO NOT EXIST as tokens
  focus ring    3px at 50% opacity of --ring
  shadows       Tailwind defaults only (xs on buttons/inputs, sm on cards)
  z-index       only 10 / 20 / 50 in use
  breakpoints   Tailwind defaults 640 / 768 / 1024 / 1280 / 1536
  sidebar       256px expanded · 48px icon · 288px mobile sheet
  page gutter   px-4 py-6 → lg:px-6 → 2xl:px-8 · NO max-width
  icons         16px default · 12px in badges · Tabler (74%) + lucide (26%)

COMPONENTS TO REDESIGN FIRST (highest blast radius)
  1. Button      6 variants × 4 sizes — every surface
  2. Card        the container for essentially all content
  3. Badge       4 stock variants doing the work of ~25 status meanings
  4. Table/Grid  the two tabular systems that need to become one
  5. Sidebar     672 lines, owns the whole shell geometry
  6. PageHeader  DOES NOT EXIST — six hand-rolled treatments to unify
  7. EmptyState  DOES NOT EXIST as a primitive — five hand-rolled versions
  8. Chart theme DOES NOT EXIST — palettes are inline per chart file
```

### K.3 Screenshots to capture from `https://beta.fermplot.com`

Ranked by design value. Capture each in **both** light and dark, at **1440px** and **390px**:

1. `/runs` — the run library with filters open, chips active, and a multi-select in progress (the AG Grid surface).
2. `/runs/<id>?tab=data` — run detail, Data tab, multi-axis chart with the PlotBuilder rail.
3. `/analytics/compare?runs=…&metrics=…` — Compare in Overlay mode, then in Grid (small-multiples) mode.
4. `/runs/<id>?tab=analysis` and `?tab=quality` — the densest tables.
5. `/data-library/metrics` — the master-detail catalog with a metric selected.
6. `/upload` — the drop zone plus a completed upload summary (the least conformant page).
7. `/` — dashboard in Customize mode (drag handles visible).
8. `/admin/access-requests` — tabbed admin table with the Approve dialog open.
9. `/login` — the auth chrome.
10. Any `/equipment` — the ComingSoon template.

### K.4 Prompts worth pairing with the screenshots

- "Replace the achromatic neutral base with a palette anchored on the fermPlot aqua `#5CC6B1`, keeping WCAG AA on all text pairs in both themes."
- "Design a semantic colour set — success / warning / info / neutral / error — as tokens, and map the ~25 status values in §G.13 onto Badge variants."
- "Design a single categorical series palette that works on both a `#FFFFFF` and a `#0A0A0A` ground, for up to 12 simultaneous run series plus 4 y-axes."
- "Design a `PageHeader` primitive that resolves the six treatments in §B.4 and decides whether the title lives in the top bar or on the page."
- "Design an `EmptyState` and a `LoadingState` primitive that absorb the five and four hand-rolled variants."
- "Unify the AG Grid and shadcn Table visual languages into one data-table specification with density options."
