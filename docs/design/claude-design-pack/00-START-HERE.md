# fermPlot × Claude Design — briefing pack

Built 2026-08-24 from: a web-research pass on Claude Design (Beta, June 2026 release), a
read-only audit of `fermplot-redesign/frontend`, and a signed-in Chrome tour of
https://beta.fermplot.com (59 screenshots, cropped to page content in `screens/`).

## What's in here

| Path | Use it for |
|---|---|
| `01-design-system-setup.md` | What to type and attach in **Design systems → New design system**, and what to correct in the generated result |
| `02-master-brief.md` | The product/user/constraints brief. Paste at the top of **every** Claude Design project |
| `03-screen-briefs.md` | One prompt per surface, in priority order, with the screenshots to attach and the specific problems to solve |
| `04-handoff-readme.md` | The README to give Claude Code when a design comes back (Next 15 / Tailwind v4 / shadcn) |
| `screens/` | 59 "before" screenshots, 1440×750 (and 500-wide narrow), browser chrome removed |
| `brand/` | `fermplot_logo.png` (only brand asset that exists), marketing OG image, two old dashboard/graph marketing renders |
| `tokens/` | `globals.css` (current shadcn scaffold — the tokens to replace) and `components.json` |
| `reference/` | The three long reports: Claude Design research (853 lines), design foundations audit (2,126 lines), beta visual audit |

## Decisions already made (see the summary page for the reasoning)

1. **Set up a custom design system in the web UI first. Do not pick a preset.** Presets Nocturne / Broadsheet are literally the "AI default looks" Anthropic's own guidance tells you to avoid; Modernist et al. carry someone else's identity. fermPlot has a real mark with a real palette that has never reached the product.
2. **Do not run `/design-sync` yet.** It uploads the *real compiled components* — today those are unbranded stock shadcn, so it would anchor Claude Design to exactly the look you're replacing, and a first sync is a multi-hour, high-token job. Run it *after* the redesign lands in code, to lock the new components in for every future project.
3. **Model: Opus 5** (the picker default) for every direction-setting generation. Sonnet 5 only for mechanical passes ("make this responsive", "swap icons"). Never switch models mid-direction.
4. **Order of work:** design system → 3 directions via *Color + type pairing* → nail **Run detail** (the hero surface) → Runs list → Compare → Dashboard + shell → Data Library/Metrics → Upload → Auth. One project per surface.
5. **Two code fixes are prerequisites, not design work:** Geist never renders (the `--font-geist-sans` variable lives on `<body>`, Tailwind's preflight reads `--font-sans` on `<html>` — move the font classes to `<html>`), and there are no `--success/--warning/--info` tokens. Both are one-PR jobs.

## Usage-budget note

Claude Design shares your normal Claude usage pool. Every screenshot re-costs on every turn — attach 2–4 per project, not 59. Edit the previous message instead of appending when a generation misses. Duplicate the project and re-prompt when three comments in a row don't land.
