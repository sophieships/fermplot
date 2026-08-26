ChipBar — the row of MetricChips above the panel grid, plus the dashed Add metric button. Gap 6, wraps at desktop, scrolls in place at 375.

```jsx
<ChipBar onAdd={openPicker}>
  <MetricChip slot={1} label="viable cell density" unit="10⁶ cells/mL" onRemove={…}/>
  <MetricChip slot={2} label="viability" unit="%" onRemove={…}/>
  <MetricChip slot={3} label="titer" unit="g/L" onRemove={…}/>
  <MetricChip slot={4} label="IVCD" unit="10⁶ cells·h/mL" onRemove={…}/>
</ChipBar>
```

Dashed border means opt-in/add (same vocabulary as draft/stale badges). The default is the Growth preset's 4 chips — "Show all 23 metrics" is opt-in and never the default.
