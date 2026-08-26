HoverCard — the shared chart tooltip: w 304, `--popover` on `--border`, r6, shadow 12%, padding 7 9 8, rows 21px on a 12px·1fr·auto·14px grid. In product it is the ECharts tooltip formatter's markup (Radix HoverCard on the keyboard path).

```jsx
<HoverCard title="t = 186.0 h" meta="27 Feb 2025, 14:00 SGT" rows={[
  {slot:1, label:"viable cell density", value:"21.4", unit:"10⁶ cells/mL"},
  {slot:2, label:"viability", value:"96.8", unit:"%", quality:"suspect"},
  {slot:3, label:"titer", value:"3.42", unit:"g/L", quality:"good"},
]} footer={<><b>✓</b> good · <b>!</b> suspect — viability point flagged by range rule</>} />
```

Rules: ONE hover card for the whole panel grid at the shared t — never one per panel. The header is the shared t in mono 13/500 with the clock time in mono 12 muted at right — the run name is NOT the title. Values are mono 13 tabular and carry their unit in muted 12 (pH and RQ none). Quality is glyph + colour, never colour alone; the footer explains flags under a 1px `--border`.
