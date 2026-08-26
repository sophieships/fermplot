PageHeader — run title · status chip · fact row · Started/Ended/Duration · actions.

```jsx
<PageHeader
  title="fp-mab-411_singapore_1000"
  status={<Badge variant="completed"/>}
  facts={["Process scale-up study",{label:"FP-MAB-411",mono:true},"Singapore MSAT",{label:"2 L",mono:true},{label:"CHO-DG44",mono:true}]}
  meta={[{label:"Started",value:"19 Feb 2025, 20:00 SGT"},{label:"Ended",value:"4 Mar 2025, 20:00 SGT"},{label:"Duration",value:"13 d 0 h · 312 h"}]}
  actions={<><Button variant="primary" size="md">Compare</Button><Button variant="secondary" size="md">Export bundle</Button>{/* + 32×32 ghost overflow trigger, 1px --border, dots icon */}</>}
/>
```

Rules:
- Title is the run name in Geist 30/600 — never mono, never truncated; at 375 it breaks at the underscore.
- Fact row (12 muted, · separators at 55%): program, scale and organism codes are mono in the fact row (mono 13 tabular, via `{label, mono: true}`); prose facts stay sans.
- Started/Ended/Duration are mono 13 tabular under 12px muted labels, 26px column gap.
- **The header carries no orange.** Compare is chrome (primary teal), not a campaign — the one reserved `--cta` stays unspent on this screen. Actions end with a 32×32 ghost overflow trigger (1px `--border`, dots icon) whose menu holds Rename and Archive run…
- Archive lives in the ghost overflow menu with an inline required reason naming the run ("Archive run fp-mab-411_singapore_1000?"); runs are never deleted.
