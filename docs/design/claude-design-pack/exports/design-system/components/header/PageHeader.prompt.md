PageHeader shows the run title, status chip, fact row, Started/Ended/Duration and actions.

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
- Use the run name in Geist 30/600 as the title. Show the full name. At 375, break it at the underscore.
- Use muted 12 for the fact row and 55% for the · separators. Show program, scale and organism codes in tabular mono 13 via `{label, mono: true}`. Keep prose facts in sans.
- Show Started/Ended/Duration in tabular mono 13 under muted 12px labels. Use a 26px column gap.
- Keep orange out of the header. Compare is an interface control in primary teal. Leave the one reserved `--cta` unused on this screen.
- End the actions with a 32×32 ghost overflow trigger (1px `--border`, dots icon). Its menu contains Rename and Archive run…
- The ghost overflow menu requires an inline reason for archiving and names the run ("Archive run fp-mab-411_singapore_1000?"). fermPlot never deletes runs.
