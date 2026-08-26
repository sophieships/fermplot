Sheet — right-side panel for REFERENCE-while-working: run details, measurement provenance, export options, filters. The plot stays visible; the sheet never blocks it.

```jsx
<Sheet open={open} onClose={close} title="Run details — fp-mab-411_singapore_1000"
  footer={<Button variant="secondary" onClick={close}>Close</Button>}>
  FP-MAB-411 · Singapore MSAT · 2 L · CHO-DG44
</Sheet>
```

Default 400px, right-anchored, lighter scrim than Dialog. Rule of thumb: Dialog interrupts, Sheet accompanies.
