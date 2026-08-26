Tooltip — bordered popover-surface bubble, 12px, minimal shadow. For provenance facts (value + unit + timestamp), not marketing copy.

```jsx
<Tooltip label="37.02 °C · probe T2 · 14:32:05Z">
  <Badge variant="suspect" />
</Tooltip>
<Tooltip side="right" label={<span className="fp-tip__mono">sha 9f3ac21</span>}>…</Tooltip>
```

Shows on hover/focus; `open` pins it for specimens. Use `.fp-tip__mono` for IDs/hashes inside the label.
