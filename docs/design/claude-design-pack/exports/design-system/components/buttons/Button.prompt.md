Button — all interactive chrome is `--primary` teal; use `variant="cta"` (orange) for at most ONE primary call-to-action per screen, never for warnings. Runs are never deleted — destructive is for drafts, mappings and the like.

```jsx
<Button>Compare runs</Button>
<Button variant="secondary" size="sm">Export CSV</Button>
<Button variant="ghost"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 0 0 2.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 0 0 1.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 0 0-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 0 0-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 0 0-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 0 0-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 0 0 1.066-2.573c-.94-1.543.826-3.31 2.37-2.37c1 .608 2.296.07 2.572-1.065z"></path><path d="M9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0"></path></svg> Settings</Button>
<Button variant="destructive">Discard draft</Button>
<Button variant="cta">Upload</Button> {/* max one per screen */}
```

Variants: primary, secondary (bordered), ghost, destructive, cta. Sizes: sm 28 (12px) / md 32 / lg 36 (both 14px). Icons: Tabler, always inline SVG (24px grid, stroke-width 2, currentColor) before the label — never a webfont.
