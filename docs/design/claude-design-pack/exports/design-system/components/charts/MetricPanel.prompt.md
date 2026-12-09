MetricPanel is the card around one ChartFrame. It uses `--card` on a 1px `--border`, radius 8 and padding 10/12. The header row has height 24. It contains a 12×3 swatch, a 14/500 title, a muted mono 12 unit and a 24×24 ghost menu button.

```jsx
<MetricPanel title="viable cell density" unit="10⁶ cells/mL" swatch="var(--chart-1)"
  footnote="showing 800 of 5,214 points · extrema preserved" onMenu={openMenu}>
  <ChartFrame … />
</MetricPanel>
<MetricPanel title="titer" unit="g/L" error="Query timed out after 30 s" onRetry={retry}
  footnote="no data rendered · last good load 4 min ago" />
```

Rules:
- Show only the metric name and unit in the panel title. Use mono 12 for the unit. Omit units from the axis and individual observations. pH and RQ have no units. Show none for either metric.
- Use a footnote for facts about this panel's data, such as downsampling or "offline, no downsampling". Use a banner above the grid for a condition that spans panels (N panels failed). Keep disclosures out of banners.
- A failed panel keeps its frame. State the cause in `--error` on `--error-bg` inside the same 168px body. Use a secondary button for Retry. Keep the footnote ("no data rendered · last good load 4 min ago"). Other panels keep rendering.
- Keep the order and dimensions fixed (header 24, gap 4px, chart 168, footnote row). Loaded, failed and skeleton panels have identical heights in pixels, so nothing reflows.
