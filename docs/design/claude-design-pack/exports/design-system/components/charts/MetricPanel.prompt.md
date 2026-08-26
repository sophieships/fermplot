MetricPanel — the card around one ChartFrame. `--card` on 1px `--border`, r8, padding 10/12, header row 24: swatch 12×3 · title 14/500 · unit mono 12 muted · 24×24 ghost menu button.

```jsx
<MetricPanel title="viable cell density" unit="10⁶ cells/mL" swatch="var(--chart-1)"
  footnote="showing 800 of 5,214 points · extrema preserved" onMenu={openMenu}>
  <ChartFrame … />
</MetricPanel>
<MetricPanel title="titer" unit="g/L" error="Query timed out after 30 s" onRetry={retry}
  footnote="no data rendered · last good load 4 min ago" />
```

Rules:
- **Panel title = metric name + unit, nothing else.** The unit lives in the title (mono 12), never repeated on the axis or per point. pH and RQ carry no unit and show none.
- **Footnote vs banner**: a fact about THIS panel's data (downsampling disclosure, "offline, no downsampling") is a footnote; a condition spanning panels (N panels failed) is a banner above the grid. Never promote a disclosure to a banner.
- **Failure keeps the frame**: cause stated in `--error` on `--error-bg` inside the same 168px body, Retry is a secondary button, and the footnote stays ("no data rendered · last good load 4 min ago"); sibling panels keep rendering.
- Panel geometry is fixed — header 24 → 4px gap → chart 168 → footnote row — so loaded, failed and skeleton panels are pixel-identical in height and nothing reflows.
