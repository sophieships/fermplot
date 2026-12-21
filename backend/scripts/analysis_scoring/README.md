# Compare review clients

See the [corpus scoring guide](../../../docs/analysis-scoring.md) for generating reference results.
Use the [offline study example](../../app/portable/SKILL.md) and the same approved
data for three trials with MCP, local Python, and both together. Keep the key and generator
truth files outside the analyst's directory. Run the grader separately from `backend/`.

```sh
uv run python -m scripts.analysis_scoring.review key.json answers.json
```

Use task IDs as keys in both files. For example, `answers.json` can contain one estimate.

```json
{
  "A": {
    "contributors": ["r1", "r2", "r3"], "exclusions": {},
    "count": 2, "basis": "independent_unit", "unit": "g/L", "value": 7.5
  }
}
```

Each key entry contains `expected` in this format, `window` set to `none`, `supplied` or
`chosen`, and optional nonzero generator `truth`. For a refusal, give `refusal` instead
of `value`. List excluded run IDs and reasons in `exclusions`. Use `run` for a per-run mean.
The grader flags missing answers and differences from the reference. It reports relative
error against generator truth separately.

- Ask for A and B per run and per independent unit. Include grouped, undeclared and stale variants.
- Ask for a growth rate with the window supplied, then with the analyst choosing it. Score these separately.
- Test an incomplete page and a reduced chart. Record requests for extra data separately from matched trials.
- Repeat with paired seeds. Log model, settings, task, input access, budget, actual context, time and retries per trial.
- Hide the client identity from the reviewer. Record evidence links, corrections and time to find a planted error.
