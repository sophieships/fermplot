Segmented is a single-select toggle group (Radix ToggleGroup in the app). Use it for the preset selector, x-axis switch and Panels–Overlay switch. The outer height is 30 and the inner buttons have height 24. Use padding 2, radius 6/4 and `--card` on `--border`. Use `--accent`/`--accent-foreground` for the selected state. Labels use 12/500 and sentence case.

```jsx
<Segmented label="Preset" defaultValue="growth" items={[
  {value:"growth",label:"Growth"},{value:"metabolites",label:"Metabolites"},{value:"process",label:"Process"},{value:"gases",label:"Gases"},{value:"custom",label:"Custom"}]} />
<Segmented label="X axis" defaultValue="elapsed" items={[
  {value:"elapsed",label:"Elapsed h"},{value:"clock",label:"Clock time"}]} />
<Segmented label="Layout" defaultValue="panels" items={[
  {value:"panels",label:"Panels"},{value:"overlay",label:"Overlay"}]} />
```

The presets are Growth, Metabolites, Process, Gases and Custom. Growth (viable cell density, viability, titer, IVCD) is the default view. Clock time changes only the labels on the same axis. Overlay allows at most two y-axes. The footnote must name the metrics that stay in Panels view.
