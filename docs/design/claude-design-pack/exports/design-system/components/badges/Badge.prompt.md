Badge — status, quality and validation chips. Never colour alone: quality chips always carry a glyph (✓ ! ✕) plus a label.

```jsx
<Badge variant="running" />
<Badge variant="aborted" />           {/* brick — distinct from event orange */}
<Badge variant="good" />              {/* ✓ Good */}
<Badge variant="suspect">Suspect — drift</Badge>
<Badge variant="stale" />             {/* dashed, neutral */}
```

Run status: draft (dashed) / pending (amber) / running (blue) / completed / failed / aborted (brick) / archived (solid neutral). Quality: good, suspect, bad. Validation: info, warn, error, stale.
