Skeleton and SkeletonPanel show static loading blocks. Use `--muted` and radius 4, with `--muted` at 62% for the plot block. Do not use a pulse or shimmer. The system allows only 120ms color transitions.

```jsx
<div style={{display:"grid",gridTemplateColumns:"repeat(3,1fr)",gap:16}}>
  <SkeletonPanel/><SkeletonPanel/><SkeletonPanel/>
</div>
```

The skeleton reuses the panel grid's columns, 16px gaps and 245px panel height. The height includes the frame, padding, 24 header, 168 plot block and footnote line. Nothing reflows when data arrives. Keep the page header and tabs out of the skeleton. They render immediately from the route.
