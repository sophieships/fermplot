# beta.fermplot.com — visual / UX audit

- **Date:** 2026-08-24
- **Browser:** local macOS Chrome ("Browser 1", deviceId `46edb910…`), signed in as Sophie (sophie@fermplot.com, workspace **Demo Lab**, workspace role *Scientist*, platform role *Admin*)
- **Viewport:** 1440×900 window → 1440×757 CSS viewport (Chrome chrome + the "Claude started debugging" infobar eat the top ~143 px; that grey banner appears in every screenshot and is **not** part of the app)
- **Theme during the tour:** `system` → resolved dark. Light mode was exercised for 3 pages and the theme was returned to `system` at the end (verified: `localStorage.theme === "system"`, `<html class="dark">`).
- **Data:** 1,010 runs / 1,020 ingestions, seeded synthetic corpus (`company_history_1k`).

Screenshots live in `../shots/`. All are 1440×900 window captures except the mobile set (500×844 — see caveat in §15).

---

## 1. Screenshot index

| File | Page / state |
|---|---|
| `01-dashboard.png` | `/` dashboard, above the fold |
| `01b-dashboard-scrolled.png` | `/` dashboard, scrolled to Recent activity |
| `02-runs-list.png` | `/runs`, default list, 50 rows/page |
| `02b-runs-more-filters.png` | `/runs` with "More filters" row expanded |
| `02c-runs-search-filtered.png` | `/runs?search=mab-411` — filter chip + "Clear all" rail |
| `02d-runs-grouping-dropdown.png` | `/runs` grouping select open (Experiment / Status / None) |
| `02e-runs-group-by-experiment.png` | `/runs` grouped by experiment — single "No experiment · 50 runs" row |
| `03a-run-overview-top.png` | `/runs/6fe95199…` Overview: header, status, tab bar, Description, Details |
| `03b-run-overview-metadata.png` | Run Overview scrolled — Metadata key/value grid |
| `03c-run-data-tab-variables.png` | Run → Data: "Plotted variables" checkbox wall (23 vars, Y1–Y4) |
| `03d-run-data-chart.png` | Run → Data: 20-series overlay chart with 4 stacked right axes |
| `03e-run-data-chart-brush.png` | Same chart scrolled to the range-brush strip |
| `03f-run-analysis-tab.png` | Run → Analysis: Derived metrics + Analysis runs (both empty) |
| `03g-run-assays-tab.png` | Run → Assays: "Add Assay Result" form |
| `03h-run-assay-results-table.png` | Run → Assays: Assay Results table |
| `03i-run-quality-tab.png` | Run → Quality: Data Quality Actions + empty Curation History |
| `03j-run-mappings-tab.png` | Run → Mappings: column→metric table with Confirm buttons |
| `03k-run-events-tab.png` | Run → Events: 4-row phase table |
| `03l-run-overflow-menu.png` | Run header "…" menu (Rename / Archive disabled + reason) |
| `03m-run-export-bundle-dialog.png` | "Export bundle" modal (6 checkboxes, Cancel / Download) — cancelled, nothing downloaded |
| `04a-analytics-top.png` | `/analytics`: KPI row + empty "Recent analyses" |
| `04b-analytics-breakdown.png` | `/analytics`: Run breakdown bars + "Compare runs" CTA |
| `05a-compare-empty-state.png` | `/analytics/compare` with nothing selected |
| `05b-compare-overlay-absolute.png` | Compare, 3 runs, Overlay + Absolute (+ downsample warning) |
| `05c-compare-series-table.png` | Compare → Series Table (46 series), right columns clipped |
| `05d-compare-overlay-relative.png` | Compare, Overlay + Relative time |
| `05e-compare-grid-view.png` | Compare → Grid (small multiples, "Virtualized" badge) |
| `05f-compare-grid-scrolled.png` | Compare Grid scrolled inside its inner scroller |
| `06-projects-coming-soon.png` | `/projects` — Coming Soon placeholder |
| `07a-data-library.png` | `/data-library` — Data sources table (1,020 ingestions) |
| `07b-metrics-empty-detail.png` | `/data-library/metrics` — list rendered, detail pane blank |
| `07c-metrics-detail-selected.png` | `/data-library/metrics` with "Agitation Rate" selected |
| `08-upload-dropzone.png` | `/upload` — dropzone + Recent uploads (nothing uploaded) |
| `09-equipment-coming-soon.png` | `/equipment` — Coming Soon placeholder |
| `10-reports-coming-soon.png` | `/reports` — Coming Soon placeholder |
| `11-team-coming-soon.png` | `/team` — Coming Soon placeholder (no CTA) |
| `12-admin-access-requests.png` | `/admin/access-requests` — Pending tab, empty |
| `13a-request-access.png` | `/request-access` (viewed only, never submitted) |
| `13b-forgot-password.png` | `/forgot-password` (viewed only) |
| `13c-invite-accept-invalid.png` | `/invite/accept` with no token → "This invite no longer works" |
| `14a-sidebar-analytics-expanded.png` | Sidebar "Analytics" group expanded (Overview / Compare) |
| `14b-404-page.png` | `/does-not-exist` 404 |
| `14c-command-palette.png` | ⌘K palette, empty query |
| `14d-command-palette-results.png` | ⌘K palette, query "mab" → run results |
| `14e-user-workspace-menu.png` | User menu: identity, workspace, platform role, workspace switcher |
| `14f-sidebar-collapsed.png` | Sidebar collapsed (fully hidden, no icon rail) |
| `14g-dashboard-light-mode.png` | `/` in light theme |
| `14h-run-chart-light-mode.png` | Run → Data chart in light theme |
| `14i-runs-light-mode.png` | `/runs` in light theme |
| `14j-compare-light-mode.png` | `/analytics/compare` in light theme (black pill toggles) |
| `14k-settings-404.png` | `/settings` URL → 404 (Settings is a modal, not a route) |
| `14l-settings-dialog.png` | Settings modal (Theme only) |
| `14m-get-help-dialog.png` | Get Help modal |
| `14n-dashboard-customize-mode.png` | Dashboard "Customize" edit mode with drag handles |
| `15a-mobile-dashboard.png` | Narrow viewport (500 px) `/` |
| `15b-mobile-runs.png` | Narrow viewport `/runs` |
| `15c-mobile-run-detail-chart.png` | Narrow viewport run → Data |
| `16-runs-empty-state.png` | `/runs?status=running` → "No runs match your filters" |
| `17-run-detail-alt-run.png` | A second run detail (fp-mab-411_cork_0952) for consistency check |

---

## 2. Observed navigation structure

Left sidebar, top → bottom, exact labels and icons:

**(brand)** `fermPlot` with a small flask/beaker glyph → `/`

**Primary (ungrouped, no section label)**
1. `Dashboard` — 4-square grid icon → `/`
2. `Runs` — line-chart-with-dots icon → `/runs`
3. `Analytics` — bar-chart icon — **button, not a link**; chevron-right that rotates to chevron-down and reveals:
   - `Overview` → `/analytics`
   - `Compare` → `/analytics/compare`
4. `Access Requests` — person-plus icon → `/admin/access-requests`

**Section label: `Data`**
5. `Upload` — upload-arrow icon → `/upload`
6. `Data Library` — database icon → `/data-library`
7. `Metrics` — card/rows icon → `/data-library/metrics`

**Footer**
8. `Settings` — gear — **button**, opens a modal (Theme only). The URL `/settings` 404s.
9. `Get Help` — question-circle — button, opens a modal.
10. `Search` — magnifier — button, opens the ⌘K palette.
11. User card: `S` avatar (blue), `Sophie`, `sophie@fermplot.com`, `Demo Lab`, with a `⋮` that opens the account/workspace menu (Workspace → Demo Lab · Scientist; Platform role → Admin; Switch workspace → Demo Lab / Sophie's Lab; Sign out).

**Top bar:** sidebar-toggle icon, `|`, breadcrumb (`Analytics / Compare`, `Runs / fp-mab-411_singapore_1000`, and on the 404 page the auto-title-cased slug `Does Not Exist`), right-aligned `Search…  ⌘ + K` button and a theme-toggle icon button (monitor = system, sun = light, moon = dark).

**Routes reachable but absent from the nav:** `/projects`, `/equipment`, `/reports`, `/team` (all Coming Soon), `/login` (redirects to `/runs` when signed in), `/request-access`, `/forgot-password`, `/invite/accept`.

---

## 3. JS extraction results

### (a) CSS custom properties on `:root` (semantic set)

245 custom properties are defined in total; ~220 of them are Tailwind v4's own primitive scale (`--color-amber-500`, `--text-sm`, `--spacing`, …). The app-level semantic tokens are:

```
--background            oklch(14.5% 0 0)      --foreground           oklch(98.5% 0 0)
--card                  oklch(20.5% 0 0)      --card-foreground      oklch(98.5% 0 0)
--popover               oklch(20.5% 0 0)      --popover-foreground   oklch(98.5% 0 0)
--primary               oklch(92.2% 0 0)      --primary-foreground   oklch(20.5% 0 0)
--secondary             oklch(26.9% 0 0)      --secondary-foreground oklch(98.5% 0 0)
--muted                 oklch(26.9% 0 0)      --muted-foreground     oklch(70.8% 0 0)
--accent                oklch(26.9% 0 0)      --accent-foreground    oklch(98.5% 0 0)
--destructive           oklch(70.4% .191 22.216)
--border                oklch(100% 0 0/.1)    --input                oklch(100% 0 0/.15)
--ring                  oklch(55.6% 0 0)      --radius               .625rem
--chart-1  oklch(48.8% .243 264.376)   (blue)
--chart-2  oklch(69.6% .17  162.48)    (green)
--chart-3  oklch(76.9% .188 70.08)     (amber)
--chart-4  oklch(62.7% .265 303.9)     (violet)
--chart-5  oklch(64.5% .246 16.439)    (red)
--sidebar               oklch(20.5% 0 0)      --sidebar-foreground   oklch(98.5% 0 0)
--sidebar-primary       oklch(48.8% .243 264.376)
--sidebar-primary-foreground oklch(98.5% 0 0)
--sidebar-accent        oklch(26.9% 0 0)      --sidebar-accent-foreground oklch(98.5% 0 0)
--sidebar-border        oklch(100% 0 0/.1)    --sidebar-ring         oklch(55.6% 0 0)
```

**These are, value for value, the unmodified shadcn/ui default dark palette.** Every neutral is chroma-0 (`0 0`) — there is no brand hue anywhere in the chrome. `--chart-1…5` are the stock shadcn chart colors. `--sidebar-width` / `--font-sans` / `--font-mono` resolve to empty strings at `:root`.

### (b) `document.fonts`

```
Geist          100 900 normal  unloaded   (×5 faces)
Geist Fallback normal normal   unloaded
Geist Mono     100 900 normal  unloaded   (×5)
Geist Mono     100 900 normal  loaded
Geist Mono Fallback normal normal loaded
AdobeClean-Regular / AdobeClean-Bold  loaded   (injected by a browser extension, not the app)
```

### (c) Distinct computed values across all 374 elements on `/` (top values)

```
font-family : "ui-sans-serif, system-ui, sans-serif, Apple Color Emoji, …"  ×373
              "Geist Mono", "Geist Mono Fallback"                           ×1
color       : oklch(0.985 0 0)  ×269   |  oklch(0.708 0 0) ×85  |  rgb(255,255,255) ×18
              rgba(0,0,0,0) ×1        |  oklab(0.985 0 0 / 0.7) ×1
background  : rgba(0,0,0,0) ×356 | oklch(0.205 0 0) ×8 | oklab(1 0 0 / .045) ×5
              oklch(0.145 0 0) ×2 | oklch(0.488 .243 264.376) ×1 | oklch(1 0 0/.1) ×1
              oklch(0.269 0 0) ×1
font-size   : 16px ×203 | 14px ×159 | 12px ×7 | 24px ×3 | 30px ×1 | 10px ×1
font-weight : 400 ×316 | 500 ×48 | 600 ×6 | 700 ×4
radius      : 0px ×334 | 8px ×30 | 14px ×7 | 10px ×2 | 4px ×1
```

**Finding — Geist is shipped but never applied.** `body.className` is `__variable_246ccd __variable_c29908 antialiased`, and `getComputedStyle(body).getPropertyValue('--font-geist-sans')` returns `"Geist","Geist Fallback"` — so the next/font variables *are* on `<body>`. But nothing maps them onto Tailwind's `--font-sans`, so `font-sans` falls through to the framework default `ui-sans-serif, system-ui, …`. Every text node on the page renders in the OS UI font (SF Pro on this Mac), and Geist Sans is downloaded but never rasterised. Only `Geist Mono` is actually used — on exactly **one** element (the metric key `agitation` on the metric detail pane).

### (d) Theme attributes

`document.documentElement.className === "dark"` (no `data-theme`; `dataTheme === null`). Theme is stored in `localStorage.theme` with values `light` | `dark` | `system`; the toggle cycles system → light → dark → system.

### (e) Viewport

`innerWidth 1440 × innerHeight 757`, `devicePixelRatio 1`. Narrow pass: `innerWidth 500 × innerHeight 701`; `document.documentElement.scrollWidth 496` vs `clientWidth 485` — an 11 px horizontal overflow on `<html>`/`<body>`/the sidebar wrapper/`main`, i.e. the whole document scrolls sideways at narrow widths.

---

## 4. Surface-by-surface notes and critique

### 4.1 `/` Dashboard — `01`, `01b`, `14n`

**Layout.** Page title `Dashboard` (30 px/700) with a `Customize` outline button. Then a 3-up KPI row (Runs in workspace 1,010 / Completed runs 1,010 / Ingestions last 7 days 1,020), then an asymmetric 2-column band — "Activity, last 14 days" (a ~600×400 bar chart) beside a "Quick Actions" card with three square icon buttons — then a single narrow "Recent activity" card pinned to the left ~330 px of a 1,130 px content well.

**What works.** The KPI cards are clean and the numbers are genuinely legible (30 px numerals, muted 14 px caption). Recent activity rows pair an icon, a two-line label and a right-aligned timestamp — a good, scannable row pattern. The `Customize` affordance with `Reset Layout` / `Done Editing` is a nice touch.

**What's weak.**
- **The layout collapses to the left.** Below the KPI row the page is ~45 % empty. "Quick Actions" is a 300 px card with 3 buttons floating next to a chart; "Recent activity" is a 330 px column with a whole screen of void to its right. On a 1440 px display this reads as an unfinished grid, not a considered one.
- **The activity chart is a lie by axis.** All 1,010 runs were seeded on one day, so the chart is 12 empty day-slots, one 1,000-tall spike, and a y-axis to 1,200. Nothing about the chart's design degrades gracefully for this — no "1 day has data" hint, no auto-zoom, no log option. It is the first chart a new user sees and it teaches them nothing.
- **Three KPIs that are the same number.** "Runs in workspace 1,010" and "Completed runs 1,010" sit side by side with identical values and near-identical captions ("Every run you can see here" / "Runs that finished"). Two-thirds of the KPI row carries one bit of information.
- **KPI icons are decorative and near-invisible** (muted grey, 16 px, top-right). They repeat the label rather than adding a category or trend.
- **No deltas, no trend, no time context** on any KPI. "Ingestions, last 7 days" is the only card with a window, and it isn't stated on the others.
- **Customize mode is half-wired** (`14n`): drag handles appear on the Activity card, Quick Actions and the *third* KPI card only — the first two KPI cards get no handle, so the affordance is inconsistent and the drag target for the KPI row is ambiguous.

### 4.2 `/runs` — `02`, `02b`–`02e`, `16`

**Layout.** Filter bar (search field, `All Status` select, `No Grouping` select, `More filters` toggle, "Showing 1–50 of 1010", `Export CSV`), an optional second filter row (All programs / All sites / All models / All anomaly profiles / All scales / free-text tag), an optional chip rail (`Search: "mab-411" ×` … `Clear all`), then a fixed-height table with an internal vertical scroller, then `Page 1 of 21` + Previous/Next.

**Density & type.** Rows are ~38 px, 14 px text, generous 16 px cell padding. Status is a green pill (`completed`, lowercase, `oklch` green-on-dark). Nine columns: Name, Status, Start Time, End Time, Duration, Created At, Program, Site, Scale (L).

**What works.** The filter bar is the best-composed control cluster in the app — everything is on one line, the chip rail plus `Clear all` makes active filters legible and reversible, and result counts update live ("1–50 of 84"). The empty state (`16`) is genuinely good: icon, "No runs match your filters", an explanatory line, and a `Clear filters` button.

**What's weak.**
- **The table cannot be sorted.** Every `columnheader` is a plain cell (verified in the a11y tree: no button, no `aria-sort`), and clicking "Start Time" or "Duration" does nothing. For a 1,010-row scientific dataset with Duration, Scale and three timestamps, this is the single biggest functional gap on the page.
- **Nested scrolling.** The table body has its own scrollbar inside a fixed-height card while the page also scrolls, and the header row does not stick to the viewport — you scroll the inner region and lose the column headers. Two scrollbars, one table.
- **Horizontal truncation with no recovery.** `Site` shows "Singapore …", `Name` shows "fp-mab-411_singapore_10…" — the two most identifying columns are the ones being cut, and there is no tooltip, no column resize, no horizontal scroll affordance, and no way to hide `Scale (L)` (which is 2 for almost every row).
- **Group-by-Experiment is broken in practice** (`02e`): the corpus has no experiments, so the whole table collapses to one row — "No experiment · 50 runs" — over ~350 px of dead black, with all nine now-empty column headers still rendered above it. Nothing tells the user why, and the group is collapsed by default with no "expand all".
- **Selection checkboxes lead nowhere.** Every row has a checkbox and there is a select-all in the header, but no bulk-action bar ever appears (I selected nothing destructive; the toolbar simply has no slot for it). Dead affordance.
- **"More filters" hides five of the six filters** behind a toggle while `All Status` and `No Grouping` stay out. The split looks arbitrary — status is no more important than program or site.
- **Grouping is a `<select>` where it should be a segmented control** — three fixed options ("Group by Experiment", "Group by Status", "No Grouping"), each phrased as a sentence, in a dropdown that reads like a filter.

### 4.3 `/runs/{id}` — the run detail (most important surface) — `03a`–`03m`, `17`

**Header.** Breadcrumb `Runs › fp-mab-411_singapore_1000`; H1 (30 px/700, monospace-ish underscored slug) with a green `completed` pill; a muted "Started: … Ended: …" line; right-aligned `Compare`, `Export bundle…`, `…`. Below: a 7-item pill tab bar — **Overview · Data · Analysis · Assays · Quality · Mappings · Events** — driven by `?tab=`.

**Overview (`03a`, `03b`).** Three stacked full-width cards: *Description* (one sentence in a 100 px-tall card), *Details* (a 2-column label/value grid, 11 fields), *Metadata* (a 2-column grid of 16 raw keys — `seed`, `csv_sha256`, `truth_sha256`, `entry_fingerprint`, `corpus_fingerprint`, `manifest_schema_version`…).

- The *Description* card spends a whole card and ~100 px of vertical space on 8 words. It should be a subtitle under the H1.
- *Metadata* dumps snake_case database keys straight at the user (`operation_mode`, `expected_demo_tags`, `generator_revision`) beside human-cased Details labels ("Start Time", "Scale (L)") — two naming systems, adjacent, in the same visual grid.
- Four 64-char hex fingerprints wrap across two lines each in body-weight sans (**not** monospace), so they are simultaneously unreadable and un-scannable. There is no copy button on any of them.
- *Latest analysis · No analysis yet · **Open Analysis*** is a link rendered as plain underlined text inside the Details grid — the only inline action in the card, styled unlike every other action on the page.
- No summary numbers anywhere: no measurement count, no series count, no duration-in-hours, no yield. A run's landing tab tells you less about the run than the row you clicked to get here.

**Data tab (`03c`, `03d`, `03e`) — the heart of the product, and the weakest screen.**
- "Plotted variables" renders **23 checkboxes, all checked, each with its own axis `<select>`**, wrapped into 5 ragged rows spanning the full 1,130 px width — roughly 350 px of controls above the fold before you see a single data point. Y-axis groups are labelled `Y1 RPM`, `Y2 mM`, `Y3 kg`, `Y4 um` with a coloured dot; Y4 carries an amber `mixed units` badge and holds **16** of the 23 variables.
- Consequently the default chart (`03d`) is 20 overlaid series on 5 axes. Concentrations, percentages, temperatures, cell densities and productivities are all mashed onto one 0–180 left scale plus four right scales. Nothing is readable.
- The **four stacked right-hand y-axes consume ~330 px** (~30 % of the plot width), and the fifth axis title — "Cell Diameter (um), Cell Specific Productivity (pg/cell/day), CER (mmol/L*hr)" — is rendered vertically and **clipped by the card edge**.
- The legend is a single non-wrapping row that is cut mid-word ("…DO (%) · Fee[▸]") with a tiny `◀ 1/33 ▶` pager crammed into the same line as three unlabelled icon buttons. 33 legend pages.
- Units are written in ASCII throughout: `um`, `10^6 cells/mL`, `mmol/L*hr`, `pg/cell/day`. No µ, no superscripts, no `·`.
- There is **no measurements table** anywhere on the Data tab — only the chart and a brush strip. The only tabular view of raw values is the Assays tab, which is a different data type.
- The brush/overview strip at the bottom is a dense blue noise band with no axis labels of its own.
- `Reset to auto` is permanently disabled-looking (muted grey, low contrast) even though it is the escape hatch from the mess above it.
- One `Export` button floats above the chart with no label about what it exports (image? CSV? the visible range?).

**Analysis (`03f`).** Two cards, both empty: *Derived metrics* with a Quality tri-checkbox (Good ✓ / Suspect ✓ / Bad ☐), `Run analysis` and `Recompute` buttons, an explanatory sentence, and "No analysis yet for this run."; *Analysis runs* — "No analysis runs recorded yet." Two adjacent primary-weight buttons whose difference ("Run analysis" vs "Recompute materializes a new version of every metric for this filter") is only explained in 12 px muted body copy. The empty states are bare sentences with no icon, no CTA, no explanation of what an analysis would give you.

**Assays (`03g`, `03h`).** A 9-field create form (Sample code, Sample time (h), Analyte, Value, Unit, Quality, Method, Preparation, Dilution factor, Deviation note) sits **above** the 100+ row results table. This is backwards: reading dominates writing here, and the form pushes the data below the fold on every visit. In the table itself, `Unit` and `Dilution` are `--` for **every** row while the analyte names embed the unit implicitly ("Glucose Concentration"), and Value shows 5–6 unaligned decimal places (`3.83671`, `0`, `310.7688`) in a proportional font — numbers do not line up.

**Quality (`03i`).** *Data Quality Actions*: an Action select ("Mark suspect"), **a free-text field labelled "Measurement IDs" with placeholder "UUIDs separated by commas"**, a Reason field, `Apply` and `Edit value`. This is a database console, not a curation UI. There is no path from a point on the chart, or a row in a table, to this field — the user is expected to obtain UUIDs from somewhere unstated and paste them. *Curation History* below is an empty card with a single centred grey sentence.

**Mappings (`03j`).** The best-designed table in the app: Column → Metric (a select, with the raw metric key in 12 px muted above it) → Unit → Method (`exact`) → Confidence (`100%`) → Rows → State (`Confirm`). Still: every row shows `exact`/`100%`, so two full columns carry zero variance; `Confirm` is a filled button repeated 23 times down the right edge with no "Confirm all"; and Confidence is a bare percentage where a bar or a colour would read instantly.

**Events (`03k`).** Four rows (inoculation / feed_start / induction / harvest), snake_case in the Type column, human text in Description. Created By is `seed_demo_corpus` for all four. A four-event lifecycle rendered as a table is a missed timeline.

**Overflow menu (`03l`).** `Rename…`, then a disabled `Archive…` with the greyed reason "Archiving a run needs the admin role in this workspace" rendered as body text inside the menu. Good that it explains itself; odd that a permission explanation lives in a dropdown and that Sophie is platform-Admin but workspace-Scientist (the two roles are never reconciled in the UI).

**Export bundle (`03m`).** Clean modal: title, one-line description, six pre-checked options (Run metadata, Time series, Assay results, Events, Phases, Original files), a caveat ("The audit trail travels only for a workspace admin."), Cancel / Download. Weaknesses: no size estimate, no format note, and the caveat implies a seventh item that isn't in the list.

### 4.4 `/analytics` — `04a`, `04b`

Reuses the **identical** three KPI cards from the dashboard, verbatim — same numbers, same captions, same icons — under a different H1 ("Bioprocess Analytics"). Then an empty "Recent analyses" card with a `Browse runs` button, then "Run breakdown": three side-by-side lists (Program / Site / Product), each 5 rows of label + count + a full-width progress bar.

- The bars are **useless as comparison**: the values are 84, 84, 84, 84, 83 and 204, 204, 204, 196, 192 — the bars are all ~100 % full and differ by a pixel or two. They add ink and no information, and there is no scale, total, or "of 1,010" anchor.
- Only top-5 is shown per dimension with no "see all" and no indication of how many categories exist.
- "Compare runs" is a card containing a single button — a whole card, border and 100 px of height, to hold one link that already exists in the sidebar.
- Duplicating the dashboard KPIs makes `/analytics` feel like a fork of `/` rather than a deeper view.

### 4.5 `/analytics/compare` — `05a`–`05f`, `14j`

**Layout.** H1 + selected-run chips; three segmented toggles right-aligned (`Overlay | Grid`, `Absolute | Relative`, `Warn | Strict`); a 2-column body — an *Analysis* card (~735 px) and a permanent 360 px right rail (*Runs* picker with search, "N selected · max 12", "1010 matching runs", a scrollable checkbox list, Page 1 of 21 + Previous/Next; below it a *Metrics* chip cloud); further down a *Series Table*.

**What works.** The empty state (`05a`) is correct — icon plus "Select runs from the side rail to begin comparison". Selection is URL-encoded (`?runs=…&align=relative&view=grid`), so comparisons are shareable. The Absolute/Relative time toggle is exactly the right control for this domain, and Relative genuinely fixes the alignment.

**What's weak.**
- **Absolute is the default and it is the wrong default.** With runs from different calendar months, Overlay+Absolute (`05b`) draws each run as a separate island with a wide blank gutter between them — the comparison is visually impossible until you find the Relative toggle. `05d` shows how much better Relative is.
- **A 360 px picker is permanently pinned** even after you've chosen your runs, squeezing the chart into ~700 px on a 1440 px screen. There is no collapse.
- **Three segmented toggles, no labels.** `Warn | Strict` in particular is uninterpretable — nothing on the page says what it governs.
- **A `Retry` button lives in the Analysis card header at all times**, next to "2 runs · 23 metrics · relative time", even on a successful render. It reads as a permanent error affordance.
- **"Series downsampled — 20 series downsampled to 1000 points"** renders as a full-width amber alert on every load. A routine performance behaviour is dressed as a warning; it should be a quiet footnote.
- **A `Virtualized` badge is exposed to end users** — implementation vocabulary leaking into the UI.
- **Grid view axis labels collide** (`05e`): every small multiple's x-axis reads `0 50100150200250300` as one blob, and the card titles truncate to `fp-mab-411_sing…` so you can't tell which run a tile belongs to. The number in the top-right of each tile (`1000`, `40`) is unlabelled.
- **Triple nesting of scroll**: page scroll → Analysis card scroll → virtualized grid scroll. `05f` shows the grid scrolled while the page header stays put.
- **The Series Table is clipped** (`05c`): "46 series", columns Run / Metric / Unit / Plotted / Raw / (…cut off). Two more columns exist beyond the card edge with no horizontal scrollbar visible.
- Deselecting is fiddly — I lost a run from a 3-run comparison to what looked like a single click, and the chip row and the checkbox list briefly disagreed about the selection.
- In light mode (`14j`) the active segment of each toggle becomes a **solid black pill** on white; three heavy black blocks now dominate the top-right of the page, and `Warn` (black) vs `Strict` (white) reads as two different components rather than one control.

### 4.6 `/data-library` and `/data-library/metrics` — `07a`, `07b`, `07c`

*Data sources* is a competent table: Source (filename) / Run (an underlined link) / Status (`Completed` pill, **Title-cased** here vs lowercase `completed` on `/runs`) / Rows / Size / Ingested. Header actions `Metric library` and `Upload`.
- 1,020 rows with **no search, no filter, no sort, no pagination visible** — it's a bare scroll. `/runs` has six filters; its sibling has zero.
- Rows and Size are right-aligned numbers in a proportional font.

*Metrics* is a master/detail split: a 480 px left column (search, an "Admin filters" box with *Include inactive* / *Include unreviewed*, then accordion groups — "Process Variables 18" etc.) and a detail pane.
- **On first load the detail pane is completely blank** (`07b`) — a 1,100 × 600 px empty bordered card with no message, no illustration, no "select a metric". It reads as a rendering failure.
- The detail (`07c`) is well composed: name, mono key, category + green `Reviewed` badge, Description, Properties, Alternative Names as chips, created/updated footnote. But `Edit` (outline) sits directly beside a **filled red `Delete`** at the top right — the most destructive action in the app is given the most visual weight on a reference page.
- "Admin filters" as a labelled sub-box is developer framing; *Include unreviewed* is on by default and *Include inactive* off, with no explanation of either.

### 4.7 `/upload` — `08`

Two headings' worth of explanatory copy, then a 550 × 165 px dashed dropzone with "Drag and drop a file here" + `Browse for files`, and a *Recent uploads* card (5 rows, `completed` pill, `View run` link, `See all data sources`).
- Clean, honest, and the constraint copy (".csv up to 50 MB. Columns are matched against the metric library on ingest…") is genuinely useful. This is the strongest page in the app.
- Weaknesses: the dropzone is small and left-aligned in a huge column (the whole lower half of the page is empty); there is no template/sample CSV link, no column-format hint, and no indication of what a successful ingest looks like next.

### 4.8 Coming Soon pages — `06`, `09`, `10`, `11`

Four routes (`/projects`, `/equipment`, `/reports`, `/team`) render the same template: a 96 px circular grey icon chip, an H2, two lines of description, a `🕐 Coming Soon` line, and a CTA.
- `/team` has **no CTA at all** while the other three do — an inconsistency in a four-instance template.
- None of these appear in the sidebar, so they are only reachable by typing a URL — which means the "Coming Soon" pages exist mainly to be found by accident.
- The centred, vertically-centred layout is fine but the icon chip is a flat grey circle with a muted grey glyph — the lowest-contrast element on any page.

### 4.9 `/admin/access-requests` — `12`

H1 with a small person-plus glyph inline, a one-line description, a `Pending | Approved | Declined` pill tab bar, and "No pending requests." as a lone left-aligned grey sentence with ~500 px of black beneath it. Compare with `/runs`'s empty state (icon + heading + body + CTA): the same product ships two very different empty-state treatments.

### 4.10 Auth pages — `13a`, `13b`, `13c`

All three use a shared centred-card shell: `fermPlot` logotype above a ~380 px card on the raw `--background`.
- `/request-access` (`13a`) — Name, Email, Organization *(optional)*, "What do you want to test?" *(optional)*, submit, "Already have an account? Sign in". Well organised; the `(optional)` suffix in muted grey beside the label is a nice pattern. Never submitted.
- `/forgot-password` (`13b`) — single Email field, `Send reset link`, "Remembered it? Back to sign in". Good.
- `/invite/accept` with no token (`13c`) — **the best-written screen in the product**: "This invite no longer works", a plausible-causes sentence, then two ranked recovery actions and a tertiary "Back to sign in". This is what every other empty/error state should aspire to.
- Vertical centring is inconsistent across the three (the request-access card sits noticeably higher than the other two because it's taller — they're centred on different rules).
- `/login` while signed in redirects to `/runs`, not `/`; the sidebar's `Dashboard` points at `/`. Two different "home"s.

### 4.11 Global chrome — `14a`–`14n`

- **Sidebar collapse (`14f`) hides the sidebar entirely** — no icon rail, no labels, nothing. All navigation disappears and the only way back is a 24 px unlabelled toggle at the top-left. shadcn's sidebar supports an icon-rail collapse; this build uses the "offcanvas" mode on desktop, which is the wrong choice for a nav-heavy app.
- **⌘K palette (`14c`, `14d`)** works well: sections ("Pages", "Runs"), icons, and run results annotated with `completed · FP-MAB-411 · company_history_1k`. But the palette is anchored to the *vertical centre* of the viewport rather than the upper third, so it lands over the content it's meant to filter; there is no footer hint row (`↑↓ navigate · ↵ open · esc close`); and the empty state lists only 5 pages when the app has ~10 routes.
- **Two search entry points** — a `Search…  ⌘ + K` button in the top bar *and* a `Search` item in the sidebar footer — that open the same palette. Plus a third, different search field inside `/runs`, and a fourth inside the compare rail.
- **User menu (`14e`)** is informative (workspace + role + platform role + switcher) but exposes a raw split-brain: `Demo Lab · Scientist` under WORKSPACE and `Admin` under PLATFORM ROLE, with no explanation of which one governs the disabled Archive action.
- **Settings (`14l`)** is a modal containing exactly one setting (Theme: Light / Dark / System, as three big icon buttons). `/settings` 404s (`14k`). A gear in the primary nav that opens a one-control dialog sets an expectation the app doesn't meet.
- **Get Help (`14m`)** is good: a 3-step "Getting started" list, `Show keyboard shortcuts`, and two external reference links with descriptions.
- **404 (`14b`)** is a clean 96 px "404" + heading + body + Go Home / Go Back. One bug: the breadcrumb bar above it title-cases the bad slug and presents it as a real page — `/does-not-exist` renders a breadcrumb reading **"Does Not Exist"**.
- **Light mode** works structurally (`14g`, `14h`, `14i`, `14j`) — the charts re-theme correctly, contrary to first impressions — but it is visibly less considered than dark: card borders nearly vanish against the page (`--border` at 10 % opacity inverts to a hairline), the `completed` pill's green-on-pale-green is much lower contrast than its dark counterpart, and the segmented toggles turn into heavy black blocks (§4.5).
- **No toasts were observed** during the entire tour — not on filter changes, tab switches, theme changes, or dialog cancels. Either the app has no toast system or nothing non-destructive triggers one.

### 4.12 Observed states

- **Loading skeleton** — run detail shows a proper skeleton: a title bar, a sub-line, two half-width cards and one tall full-width card, all in `oklch(.205 0 0)` rounded blocks. It is un-animated (no shimmer/pulse) and its shape does **not** match the page that replaces it (the real page has a breadcrumb, an H1 row, a tab bar and one wide card — the skeleton implies a 2-up card row that never appears).
- **Empty states** — five different treatments observed: full (icon + heading + body + CTA) on `/runs` and `/analytics/compare`; medium (heading + body + button) on `/analytics` Recent analyses; bare sentence on `/analysis` tabs, Curation History and `/admin/access-requests`; *nothing at all* on the metrics detail pane; and "Coming Soon" template on four routes.
- **Error states** — none encountered. The nearest analogues are the amber "Series downsampled" alert and the always-present `Retry` button on compare.
- **Disabled states** — `Reset to auto` (run Data tab), `Archive…` (overflow menu, with reason), `Previous` (pagination). All three use the same low-contrast muted grey, which on the dark card is close to the ~3:1 floor.

### 4.13 Narrow viewport — `15a`, `15b`, `15c`

**Caveat:** macOS Chrome refuses to resize below ~500 px wide, so the "390 × 844" pass was actually **500 × 701** CSS px. Findings hold for a phone-width class but the true 390 px case wasn't rendered.

- Sidebar correctly becomes offcanvas behind a hamburger; the top-bar search collapses to an icon button. Both good.
- The dashboard stacks cleanly to one column (`15a`).
- `/runs` (`15b`) stacks the filter controls to full-width rows (four stacked ~430 px controls before any data), `Export CSV` degrades to a bare icon button, and the table becomes a horizontally scrolling region — Name is still truncated *and* now you must scroll sideways to see Status. Pagination is pushed below the fold.
- The run Data tab (`15c`) adapts well at the control level — 23 checkboxes collapse into a single `Variables & axes` button with "23 shown · 4 axes" — but the chart itself does not: **four y-axes plus their rotated titles occupy ~45 % of a 500 px-wide plot**, x-ticks render as `0 50100150200250300`, and the tab bar overflows (`Even…` clipped) into a horizontal scroller.
- The document itself overflows horizontally by 11 px at this width (see §3e).

---

## 5. Top 15 design problems, ranked

1. **The run Data chart is unreadable by default.** 20 series, 5 axes, mixed units, on the app's most important screen. Nothing about the default state helps a scientist see anything. *(Fix: default to one axis group / 3–5 relevant series; make "show all" opt-in.)*
2. **Every plottable variable is checked on load**, producing a 350 px control wall and the chart in #1. There is no sensible starting subset and no presets ("Growth", "Metabolites", "Process").
3. **Right-hand axis stacking eats 30 % of the plot (45 % on mobile)** and the outermost axis title is clipped by the card. Four right axes is two too many.
4. **`/runs` has no column sorting** — the primary 1,010-row work surface can only be filtered, never ordered. Headers look like headers and do nothing.
5. **Geist is loaded but never applied.** The entire app renders in the OS UI font because `--font-sans` is unset; Geist Sans is downloaded and discarded. The product has no typographic identity at all.
6. **The palette is unmodified shadcn dark, chroma 0 across the board.** Every neutral is pure grey, the only saturated colours in the chrome are the blue avatar and the green status pill, and the chart colours are the stock `--chart-1…5`. This is the textbook "default shadcn look" — nothing distinguishes fermPlot from a starter template.
7. **The Quality tab asks users to paste comma-separated UUIDs.** There is no selection path from chart or table to curation. The core curation workflow is effectively unusable through the UI.
8. **Empty states are inconsistent across five different treatments**, including one surface (`/data-library/metrics` detail) with *no* empty state at all — a 1,100 × 600 blank card that reads as a crash.
9. **Compare defaults to Absolute time**, which makes cross-run comparison visually impossible until the user discovers a toggle labelled only "Absolute | Relative".
10. **Dashboard and `/analytics` duplicate the same three KPI cards verbatim**, and two of those three show the identical number with near-identical captions. Roughly half the dashboard's information budget is spent twice.
11. **Sidebar "collapse" hides all navigation** instead of collapsing to an icon rail, leaving a single unlabelled 24 px toggle as the only way back.
12. **Implementation vocabulary is exposed throughout the UI**: a `Virtualized` badge, `seed`/`csv_sha256`/`entry_fingerprint`/`manifest_schema_version` metadata keys, `snake_case` event types, `synthetic_csv` as a Method, "Measurement IDs (UUIDs separated by commas)", a permanent `Retry` button.
13. **Layouts collapse to the left and leave 40–50 % of a 1440 px screen empty** — the dashboard's lower half, the upload page, the compare grid squeezed to 700 px beside a 360 px picker that never collapses.
14. **Numeric data is set in a proportional font with no alignment or unit discipline** — assay values `3.83671` / `0` / `310.7688` don't line up, `Unit` is `--` on every row, 64-char hashes wrap in body sans, and units are ASCII (`um`, `10^6 cells/mL`, `mmol/L*hr`).
15. **Destructive and permission-bearing actions are miscalibrated**: a filled red `Delete` is the heaviest element on the metric *reference* pane; `Archive` is disabled with its explanation buried as body text inside a dropdown; and the user menu shows a workspace role (Scientist) and a platform role (Admin) that visibly disagree with no reconciliation.

*Runners-up:* the 404 breadcrumb rendering the bad slug as a page title; `/settings` 404ing while a `Settings` gear opens a one-setting modal; four "Coming Soon" pages unreachable from the nav (one of which has no CTA); the loading skeleton's shape not matching the page it precedes; light mode's near-invisible card borders; three-to-four separate search entry points; and the dashboard activity chart's y-axis scaled to 1,200 for a dataset with one populated day.

---

## 6. Method notes / caveats

- Nothing was created, mutated, deleted or submitted. Forms were viewed only; the Export-bundle dialog was opened and **cancelled**; `Group by Experiment` and the theme toggle are UI-state only and the theme was restored to `system`.
- No sign-in or sign-out occurred; the session stayed valid throughout (`/login` redirected to `/runs`, confirming an authenticated session).
- Screenshots are full-window captures via `screencapture -R` against the Chrome window's AppleScript bounds; each includes Chrome's tab strip, omnibox and the "Claude started debugging this browser" infobar. The app viewport begins ~143 px down.
- The loading skeleton could not be captured to disk (it resolves faster than a shell round-trip); it was observed live and is described in §4.12.
- Mobile pass ran at 500 px, not 390 px — macOS Chrome's minimum window width (§4.13).
