ChartFrame — the fermPlot chart frame as SVG (in product this maps 1:1 to an ECharts config; the DS component is the spec made visible). Geometry is fixed: y-gutter 34, plot height 150, x-axis band 18; grid 1px `--chart-grid`, axis rule 1px `--border`, tick labels mono 12 `--chart-axis`; series stroke 1.5.

```jsx
<ChartFrame width={313} xDomain={[0,312]} yDomain={[0,26]}
  xTicks={[{v:0},{v:72},{v:144},{v:216},{v:288}]} yTicks={[{v:0},{v:10},{v:20}]}
  series={[{points:vcd, label:"viable cell density", slot:1}]}
  events={[{x:72,label:"feed start"}]}
  phases={[{from:72,to:312,label:"production"}]}
  cursor={{x:186,label:"186 h",dots:[{y:21.4,slot:1}]}} />
```

Rules this frame asserts:
- **Units never live on the axis or per point** — the unit belongs in the panel title (see MetricPanel). pH and RQ carry no unit and show none.
- **Series colour = plot order** (`slot` 1–8 → `--chart-1…8`), never run identity. A single-series panel is labelled by its panel title (`directLabels` defaults to false); on MULTI-series frames direct labels or a legend are mandatory — chart-4 is 3.2:1 on white.
- **Orange budget**: event rules, event labels (12px sans, rotated 90°), phase bands (`--event` 4%, production only) — nothing else on the screen is orange.
- **Assay points are offline**: discrete markers (good r2.6 filled / suspect r3.2 hollow), never downsampled, never joined by a line.
- **One linked cursor for all panels**: a single t (`--primary` rule, `--primary` dots ringed `--card`, mono t-chip "186 h" on each axis band — x ticks within 34px of the cursor are hidden), and one hover card — not one per panel.
- Downsampling disclosure is a MetricPanel footnote, not drawn in the frame.
