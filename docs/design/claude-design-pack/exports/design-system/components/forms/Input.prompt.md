Input — 32px text field on `--card`, border carries the structure; teal `--ring` focus.

```jsx
<Input placeholder="Search runs…" />
<Input mono defaultValue="sha 9f3ac21" />  {/* hashes, lot numbers, numeric entry */}
<Input invalid defaultValue="-3.2" />
```

`mono` (JetBrains Mono at `--text-mono` 13px, tabular numerals) is for hashes, lot numbers and numeric entry ONLY — run names like fp-mab-411_singapore_1000 stay in Geist. `invalid` for validation errors (pairs with `<Badge variant="error">`).
