# 02 — Master brief (paste at the top of every project, then the surface prompt from 06)

Updated 2026-08-25: tables are TanStack on a semantic `<table>` (AG Grid is being removed by
#567); the final "ask me questions" paragraph is for project A only — see the note at the end.

```
PROJECT CONTEXT — fermPlot app redesign

What fermPlot is: a bioprocess data platform. Scientists upload bioreactor / AMBR CSV
exports; fermPlot ingests them into "runs", maps CSV columns to standardised metrics
(with units, valid ranges and quality rules), plots time-series, compares runs, records
offline assay results and run events (inoculation, induction, harvest), lets scientists
curate measurements (mark suspect / invalid, edit values, remap metrics — every action
ledgered and reversible), and exports bundles. Beta at beta.fermplot.com, one workspace,
~1,000 runs × 6.25M measurements of demo data.

Who uses it, as moments:
- A process scientist opening a run that finished overnight: "did the viable cell density
  and titer track the last batch, and is the pH excursion at 140 h real or a probe drift?"
  90 seconds to decide whether to dig in. Large monitor, dark theme, many tabs.
- A technician at the bench after an upload: "did my 23 columns map to the right metrics
  and units, and which rows got flagged?" Laptop, light theme, glare.
- A lead comparing 6–12 runs across two sites for a campaign review: needs one chart per
  metric with shared y-scales, relative time aligned to inoculation, and an export.

What must be true on every screen (constraints from the code and locked contracts):
- Keep the information architecture: left sidebar (Dashboard, Runs, Analytics ▸ Overview /
  Compare, Access Requests [admin only]; "Data" group: Upload, Data Library, Metrics; footer:
  Settings, Get Help, Search, user/workspace card), top bar with breadcrumb + ⌘K search +
  theme toggle. You may re-order, re-label, and change the collapse behaviour (an icon rail,
  not a hidden sidebar), but do not invent new sections. Projects / Equipment / Team /
  Reports are unbuilt "coming soon" pages — do not design for them.
- Runs are grouped by Experiment (optional). There is no Project entity.
- Run status is one of: draft, pending, running, completed, failed, aborted, archived.
- Quality is exactly three values — good / suspect / bad — and must be readable without
  colour. Validation flags (info / warn / error) are separate from quality. Derived metrics
  can be "stale".
- Workspace roles: viewer < technician < scientist < admin. A platform-admin flag exists
  separately. Permission denials are quiet 404s for hidden objects, 403 with explanation for
  visible ones.
- Units come from CSV headers and can be messy ("C", "um", "10^6 cells/mL"); the UI must
  render them typographically (°C, µm, 10⁶ cells/mL) without changing stored values.
- Numbers: tabular figures, right-aligned in tables, unit in the header not the cell,
  sensible precision, never a bare "--" for a missing unit.
- Every data surface needs: loading (stable-size skeleton that matches the final layout),
  empty (one consistent treatment: icon + heading + one sentence + one action), error
  (keep the last good content, banner + retry — never replace a canvas with a blank error),
  partial failure (isolate the failed slot, summarise at top).
- Accessibility: WCAG 2.2 AA, visible focus, every status has text + icon not colour alone,
  charts get a text summary and a table alternative, 200% zoom survives, reduced motion.
- Responsive: desktop-first (1440 and 1920 are the real widths), must hold at 1024, must be
  usable at 375 (sidebar offcanvas, inspectors become sheets, primary action stays visible
  without a fixed overlay). No horizontal page scroll ever; wide tables scroll in their own
  container.
- Stack it will be built in: Next 15 app router, React 19, Tailwind v4 with shadcn/ui
  token names, Radix primitives, ECharts for charts, TanStack Table on a semantic HTML
  <table> for every table (never AG Grid — do not use AG Grid terms or its look), Tabler
  icons. Design with those parts in mind — a Sheet, a Dialog, a Tabs, a Table — and name
  them in your output.

Tone: direct, technical, quiet. Copy names things the way a scientist does (run, metric,
unit, assay, event, phase), never the way the system does (no "virtualized", no
"csv_sha256", no snake_case keys, no UUID fields for humans). Controls say exactly what
happens: "Mark 12 points suspect", not "Apply".

References — what to take from each:
- Linear: sidebar density, keyboard-first, the way status is a small typed chip.
- Observable / Datawrapper: chart typography, legend discipline, axis restraint.
- A good LIMS: how provenance and units are shown next to every number.
- Grafana: what NOT to do — do not become a wall of panels.

Anti-patterns (Anthropic's own list, plus ours): no Inter/Roboto/Arial/system fonts; no
purple-blue gradients; no cream + serif + terracotta; no near-black + acid green; no
broadsheet hairlines; no rounded cards with a left accent stripe; no emoji; no lorem; no
01/02/03 markers unless it is a real sequence; no centered layouts inside the app; no
three-column icon feature grids; no blinking status dots; no stock shadcn look — the
current app IS stock shadcn, and that is the thing we are leaving.

Signature: the one thing this design should be remembered by is the chart frame — a
plotting surface that treats units, axes and quality as first-class typography, in the
brand's aqua/navy, so a fermPlot chart is recognisable at a glance in a slide deck.

Ask me any questions you need in order to fully understand what I want before you
generate. Then produce the screen described next.
```

**Projects B and C only** (they run in parallel and must not both stall on questions):
replace the final paragraph of the block above with:

# 02 — Master brief (paste at the top of every project, then the surface prompt from 06)

Updated 2026-08-25: tables are TanStack on a semantic `<table>` (AG Grid is being removed by
#567); the final "ask me questions" paragraph is for project A only — see the note at the end.

```
PROJECT CONTEXT — fermPlot app redesign

What fermPlot is: a bioprocess data platform. Scientists upload bioreactor / AMBR CSV
exports; fermPlot ingests them into "runs", maps CSV columns to standardised metrics
(with units, valid ranges and quality rules), plots time-series, compares runs, records
offline assay results and run events (inoculation, induction, harvest), lets scientists
curate measurements (mark suspect / invalid, edit values, remap metrics — every action
ledgered and reversible), and exports bundles. Beta at beta.fermplot.com, one workspace,
~1,000 runs × 6.25M measurements of demo data.

Who uses it, as moments:
- A process scientist opening a run that finished overnight: "did the viable cell density
  and titer track the last batch, and is the pH excursion at 140 h real or a probe drift?"
  90 seconds to decide whether to dig in. Large monitor, dark theme, many tabs.
- A technician at the bench after an upload: "did my 23 columns map to the right metrics
  and units, and which rows got flagged?" Laptop, light theme, glare.
- A lead comparing 6–12 runs across two sites for a campaign review: needs one chart per
  metric with shared y-scales, relative time aligned to inoculation, and an export.

What must be true on every screen (constraints from the code and locked contracts):
- Keep the information architecture: left sidebar (Dashboard, Runs, Analytics ▸ Overview /
  Compare, Access Requests [admin only]; "Data" group: Upload, Data Library, Metrics; footer:
  Settings, Get Help, Search, user/workspace card), top bar with breadcrumb + ⌘K search +
  theme toggle. You may re-order, re-label, and change the collapse behaviour (an icon rail,
  not a hidden sidebar), but do not invent new sections. Projects / Equipment / Team /
  Reports are unbuilt "coming soon" pages — do not design for them.
- Runs are grouped by Experiment (optional). There is no Project entity.
- Run status is one of: draft, pending, running, completed, failed, aborted, archived.
- Quality is exactly three values — good / suspect / bad — and must be readable without
  colour. Validation flags (info / warn / error) are separate from quality. Derived metrics
  can be "stale".
- Workspace roles: viewer < technician < scientist < admin. A platform-admin flag exists
  separately. Permission denials are quiet 404s for hidden objects, 403 with explanation for
  visible ones.
- Units come from CSV headers and can be messy ("C", "um", "10^6 cells/mL"); the UI must
  render them typographically (°C, µm, 10⁶ cells/mL) without changing stored values.
- Numbers: tabular figures, right-aligned in tables, unit in the header not the cell,
  sensible precision, never a bare "--" for a missing unit.
- Every data surface needs: loading (stable-size skeleton that matches the final layout),
  empty (one consistent treatment: icon + heading + one sentence + one action), error
  (keep the last good content, banner + retry — never replace a canvas with a blank error),
  partial failure (isolate the failed slot, summarise at top).
- Accessibility: WCAG 2.2 AA, visible focus, every status has text + icon not colour alone,
  charts get a text summary and a table alternative, 200% zoom survives, reduced motion.
- Responsive: desktop-first (1440 and 1920 are the real widths), must hold at 1024, must be
  usable at 375 (sidebar offcanvas, inspectors become sheets, primary action stays visible
  without a fixed overlay). No horizontal page scroll ever; wide tables scroll in their own
  container.
- Stack it will be built in: Next 15 app router, React 19, Tailwind v4 with shadcn/ui
  token names, Radix primitives, ECharts for charts, TanStack Table on a semantic HTML
  <table> for every table (never AG Grid — do not use AG Grid terms or its look), Tabler
  icons. Design with those parts in mind — a Sheet, a Dialog, a Tabs, a Table — and name
  them in your output.

Tone: direct, technical, quiet. Copy names things the way a scientist does (run, metric,
unit, assay, event, phase), never the way the system does (no "virtualized", no
"csv_sha256", no snake_case keys, no UUID fields for humans). Controls say exactly what
happens: "Mark 12 points suspect", not "Apply".

References — what to take from each:
- Linear: sidebar density, keyboard-first, the way status is a small typed chip.
- Observable / Datawrapper: chart typography, legend discipline, axis restraint.
- A good LIMS: how provenance and units are shown next to every number.
- Grafana: what NOT to do — do not become a wall of panels.

Anti-patterns (Anthropic's own list, plus ours): no Inter/Roboto/Arial/system fonts; no
purple-blue gradients; no cream + serif + terracotta; no near-black + acid green; no
broadsheet hairlines; no rounded cards with a left accent stripe; no emoji; no lorem; no
01/02/03 markers unless it is a real sequence; no centered layouts inside the app; no
three-column icon feature grids; no blinking status dots; no stock shadcn look — the
current app IS stock shadcn, and that is the thing we are leaving.

Signature: the one thing this design should be remembered by is the chart frame — a
plotting surface that treats units, axes and quality as first-class typography, in the
brand's aqua/navy, so a fermPlot chart is recognisable at a glance in a slide deck.

Do not ask questions. Where the brief is ambiguous, state each assumption in one line
at the top of your reply, then produce the screen described next.

