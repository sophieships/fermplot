Skeleton / SkeletonPanel — static loading blocks: `--muted`, r4; the plot block is `--muted` at 62%. **No pulse, no shimmer** — the system allows 120ms colour transitions only.

```jsx
<div style={{display:"grid",gridTemplateColumns:"repeat(3,1fr)",gap:16}}>
  <SkeletonPanel/><SkeletonPanel/><SkeletonPanel/>
</div>
```

Rules: the skeleton reuses the EXACT panel grid — same columns, same 16px gaps, same 245px panel height (frame + padding + 24 header + 168 plot block + footnote line) — so nothing reflows when data arrives. Never skeleton the page header or tabs; they render immediately from the route.
