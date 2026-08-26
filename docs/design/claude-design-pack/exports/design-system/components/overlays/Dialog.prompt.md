Dialog — centered modal for BLOCKING decisions: confirm, archive, abort, short single-purpose forms. If the user needs to keep reading the data behind it, use Sheet instead. Runs are never deleted — archiving is the destructive-adjacent action, and it uses the primary button.

```jsx
<Dialog open={open} onClose={close} title="Archive run fp-mab-411_singapore_1000?"
  footer={<><Button variant="ghost" onClick={close}>Cancel</Button><Button>Archive run</Button></>}>
  It stays in Compare and exports until it is restored. Reason is required.
</Dialog>
```

Default 440px. One dialog at a time; never stack. `inline` renders it in-flow for specimens.
