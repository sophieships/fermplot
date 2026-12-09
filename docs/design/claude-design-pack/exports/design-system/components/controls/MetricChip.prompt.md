MetricChip shows one plotted metric in the chip bar. It uses height 26, padding 0 4 0 8, radius 4 and `--card` on `--border`. It has a 12×3 swatch in the metric's slot color, a 12/500 label, a muted mono 12 unit and an 18×18 remove button.

```jsx
<MetricChip slot={1} label="viable cell density" unit="10⁶ cells/mL" onRemove={rm}/>
<MetricChip slot={2} label="pH" onRemove={rm}/>   {/* pH and RQ: no unit, ever */}
```

The chip swatch and panel swatch match the series color for that plot order. Removing a chip removes the panel. The remaining slots keep their colors, which follow the original plot order within the session.
