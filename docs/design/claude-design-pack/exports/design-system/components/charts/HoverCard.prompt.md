HoverCard is the shared chart tooltip. It uses width 304, `--popover` on `--border`, radius 6, a 12% shadow and padding 7 9 8. It uses 21px rows on a 12px·1fr·auto·14px grid. In the app, the ECharts tooltip formatter uses this markup. Keyboard access uses Radix HoverCard.

```jsx
<HoverCard title="t = 186.0 h" meta="27 Feb 2025, 14:00 SGT" rows={[
  {slot:1, label:"viable cell density", value:"21.4", unit:"10⁶ cells/mL"},
  {slot:2, label:"viability", value:"96.8", unit:"%", quality:"suspect"},
  {slot:3, label:"titer", value:"3.42", unit:"g/L", quality:"good"},
]} footer={<><b>✓</b> good · <b>!</b> suspect — viability point flagged by range rule</>} />
```

Use one hover card for the whole panel grid at the shared t. Use the shared t in mono 13/500 as the title. Do not use the run name as the title. Show muted mono 12 clock time on the right. Show values in tabular mono 13 with their units in muted 12. Omit units for pH and RQ.

Show quality with both a glyph and a color. The footer explains the quality marks below a 1px `--border`.
