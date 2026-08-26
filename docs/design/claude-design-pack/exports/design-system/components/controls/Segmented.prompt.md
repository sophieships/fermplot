Segmented — single-select toggle group (Radix ToggleGroup in product): preset selector, x-axis switch, Panels–Overlay switch. h30 outer / 24 inner buttons, pad 2, r6/4, `--card` on `--border`, selected `--accent`/`--accent-foreground`. Labels 12/500, sentence case.

```jsx
<Segmented label="Preset" defaultValue="growth" items={[
  {value:"growth",label:"Growth"},{value:"metabolites",label:"Metabolites"},{value:"process",label:"Process"},{value:"gases",label:"Gases"},{value:"custom",label:"Custom"}]} />
<Segmented label="X axis" defaultValue="elapsed" items={[
  {value:"elapsed",label:"Elapsed h"},{value:"clock",label:"Clock time"}]} />
<Segmented label="Layout" defaultValue="panels" items={[
  {value:"panels",label:"Panels"},{value:"overlay",label:"Overlay"}]} />
```

Rules: presets are Growth · Metabolites · Process · Gases · Custom; Growth (viable cell density, viability, titer, IVCD) is the default view. Clock time is a LABEL SWAP on the same axis, never a second axis. Overlay allows at most two y-axes; the footnote must name the metrics that stay behind in Panels view.
