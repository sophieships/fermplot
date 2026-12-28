---
name: code-comments
description: fermPlot rule for code comments and docstrings. Use when adding or reviewing a comment or docstring, when the Docstring style (ruff) or Validate model docstrings CI steps fail, and when culling comments.
---

# Code comments

Keep a comment only if it serves one of these two purposes. Delete any other comment.

## 1. Docstrings that say what a thing does

Write a Google-style docstring on non-obvious Python public APIs and scientific functions;
omit restatement docstrings on obvious helpers. Ruff checks docstring format (`D2xx`–`D4xx`,
Google convention in `backend/pyproject.toml`; tests are exempt) and does not require a
docstring on every module, class, or public function (`D100`–`D104` and `D107` are ignored).
`app.models.base` and `app.models.domain` are rendered by Sphinx autodoc, and
`backend/scripts/validate_model_docstrings.py` rejects any mapped ORM model class there
whose docstring is missing or under 50 characters.

- Summary line first: what the function returns or does, not how.
- `Args`, `Returns`, `Raises` only when the type hints do not already say it.
- Class docstrings: purpose, plus `Attributes` for ORM models.
- No history, no examples unless usage is not obvious from the signature, no restating
  the type annotations.

TypeScript has no docstring requirement. A one-line `/** */` on an exported function or
type is fine when the name does not carry the contract. Do not annotate every field,
constant and prop.

## 2. Comments that stop someone from breaking something

Keep a comment only when the code does something a competent reader would otherwise
"fix", and the comment says what breaks. Examples include Postgres planner behavior,
a Vite or ECharts quirk, or a bug that an issue number identifies. A production incident,
a rule in `docs/architecture.md` or `docs/scientific-methods.md`, or a CI constraint also
qualifies.

Form: one to three lines, literal language, present tense, the reason first.

```python
# `>=` not `>`: the upper bound is exclusive and equal bounds must be an empty window (#546).
```

```ts
// Keep queryKey keyed by run data_revision: TanStack Query otherwise serves stale
// series points across an ingestion commit (#546).
```

## Delete

- Comments that restate the code or the name (`// the first page`, `# increment counter`).
- Section banners, narrative paragraphs, and design rationale about how a screen "reads".
- History such as "used to", "previously", or when a change merged.
- Any comment that the author intends as prose.
- JSDoc on fields, constants, props and locals whose name already says it.
- Test docstrings that repeat the test name.

## Never touch

Tool directives (`eslint-disable`, `@ts-expect-error`, `noqa`, `type: ignore`,
`pragma`, `fmt:`, `prettier-ignore`, `webpackChunkName`), license headers, shebangs,
Alembic revision headers, and `TODO(#issue)` lines.
