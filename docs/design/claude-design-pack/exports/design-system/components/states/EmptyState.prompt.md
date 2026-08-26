EmptyState — `--card` with a DASHED `--border` (dashed = nothing here yet, same vocabulary as draft), r8. Formula is fixed: icon + heading + ONE sentence + ONE action.

```jsx
<EmptyState title="No measurements yet"
  action={<Button variant="primary">Upload CSV export</Button>}>
  This run has no data files. Upload a bioreactor CSV export to plot it.
</EmptyState>
```

The sentence is literal and names the object — no persuasion, no exclamation. One action only; if two seem needed, the second belongs in the page chrome, not the empty state.
