Tabs — underline tablist; active tab gets 500 weight and a 2px `--primary` underline. Panels are the consumer's.

```jsx
<Tabs items={[
  {value:"overview", label:"Overview"},
  {value:"analysis", label:"Analysis"},
  {value:"assays", label:"Assays"},
  {value:"quality", label:"Quality"},
  {value:"mappings", label:"Mappings"},
  {value:"events", label:"Events", count:4},
]} defaultValue="overview" onValueChange={setTab} />
```

Optional `count` renders in JetBrains Mono at `--text-mono`. Controlled via `value` or uncontrolled via `defaultValue`.
