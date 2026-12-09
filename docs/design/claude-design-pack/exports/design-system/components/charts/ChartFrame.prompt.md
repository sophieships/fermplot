ChartFrame shows the fermPlot chart frame as SVG. It maps 1:1 to an ECharts configuration in the app. The design system component shows the spec visually.

The fixed geometry uses a y-axis gutter of 34, a plot height of 150 and an x-axis band of 18. Use a 1px `--chart-grid` grid and a 1px `--border` axis line. Use mono 12 `--chart-axis` for tick labels and a 1.5 stroke for series.

```jsx
<ChartFrame width={313} xDomain={[0,312]} yDomain={[0,26]}
  xTicks={[{v:0},{v:72},{v:144},{v:216},{v:288}]} yTicks={[{v:0},{v:10},{v:20}]}
  series={[{points:vcd, label:"viable cell density", slot:1}]}
  events={[{x:72,label:"feed start"}]}
  phases={[{from:72,to:312,label:"production"}]}
  cursor={{x:186,label:"186 h",dots:[{y:21.4,slot:1}]}} />
```

- Put the unit in the panel title (see MetricPanel). Omit units from axes and individual observations. pH and RQ have no units. Show none for either metric.
- Use plot order to assign series colors (`slot` 1–8 → `--chart-1…8`), without using run identity. For a single series, the panel title serves as the label (`directLabels` defaults to false). Frames with multiple series require direct labels or a legend because chart-4 is 3.2:1 on white.
- Use orange only for event lines, event labels (12px sans at 90°) and phase bands (`--event` at 4%, production only).
- Show offline assay results as discrete markers (good r2.6 filled / suspect r3.2 hollow). Never downsample them or join them with a line.
- Use one linked cursor for all panels at a single t. Draw a `--primary` line and `--primary` dots with `--card` rings. Show the mono t-chip "186 h" on each axis band. Hide x ticks within 34px of the cursor. Use one hover card for all panels.
- Disclose downsampling only in a MetricPanel footnote.
