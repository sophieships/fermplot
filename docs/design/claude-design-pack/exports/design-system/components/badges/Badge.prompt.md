Badge displays status, quality and validation chips. Always show a glyph (✓ ! ✕) and a label on quality chips. Color alone is insufficient.

```jsx
<Badge variant="running" />
<Badge variant="aborted" />           {/* brick — distinct from event orange */}
<Badge variant="good" />              {/* ✓ Good */}
<Badge variant="suspect">Suspect — drift</Badge>
<Badge variant="stale" />             {/* dashed, neutral */}
```

The run status variants are draft (dashed), pending (amber), running (blue), completed, failed, aborted (brick) and archived (solid neutral). Quality variants are good, suspect and bad. Validation variants are info, warn, error and stale.
