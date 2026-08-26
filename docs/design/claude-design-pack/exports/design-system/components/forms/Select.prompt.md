Select — native select styled like Input, inline Tabler chevron-down SVG.

```jsx
<Select defaultValue="vcd">
  <option value="vcd">VCD (10⁶ cells/mL)</option>
  <option value="titer">Titer (g/L)</option>
  <option value="do">DO (%)</option>
  <option value="ph">pH</option>
</Select>
```

Same 32px height, border and teal focus ring as Input. Put units in the option label, in parentheses; pH carries no unit.
