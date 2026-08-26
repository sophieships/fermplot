MetricChip — one plotted metric in the chip bar: h26, pad 0 4 0 8, r4, `--card` on `--border`; swatch 12×3 in the metric's slot colour · label 12/500 · unit mono 12 muted · 18×18 remove.

```jsx
<MetricChip slot={1} label="viable cell density" unit="10⁶ cells/mL" onRemove={rm}/>
<MetricChip slot={2} label="pH" onRemove={rm}/>   {/* pH and RQ: no unit, ever */}
```

The chip's swatch = the panel's swatch = the series colour, by plot order. Removing a chip removes the panel; the remaining slots do NOT recolour (colour follows original plot order within the session).
