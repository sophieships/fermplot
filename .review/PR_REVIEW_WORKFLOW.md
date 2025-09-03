# PR Review Workflow

This workflow guides the reviewing agent. It ensures the output matches the required structure, is saved for traceability, and is summarized as a PR comment.

## 1) Read and Understand
- Read **.review/templates/PR_REVIEW_TEMPLATE.md** in full.
- Gather PR metadata and the full diff (changed files and sub-commits).

## 2) Perform the Review
- Follow **Review Method** and **Scope & Evidence Policy** from `.review/templates/PR_REVIEW_TEMPLATE.md`.
- Produce the report using the **Output Format** (with HTML section markers) and include the **Machine-Readable Tail (YAML)**.

## 3) Write the Report File
- File path: `.review/reviews/PR_REVIEW_<pr_name>.md`
  - `<pr_name>`: sanitize the PR title — lower-case, replace spaces and `/` with `-`, remove characters other than `a–z`, `0–9`, `-`, `_`.
- The file must contain **all sections** in the template order and end with the YAML tail named `machine_readable`.
- Do not include private chain-of-thought; include evidence snippets and diffs only.

## 4) Post the PR Comment
- Read **.review/templates/PR_COMMENT_TEMPLATE.md** in full.
- Create a single top-level PR comment that:
  - Summarizes merge readiness, headline risks, wins, and next actions.
  - Links to `.review/reviews/PR_REVIEW_<pr_name>.md`.
  - Optionally includes a `<details>` block with key findings.
- For each MUST/HIGH item, consider adding inline code comments at the exact `path:line` in the PR.

## 5) Validation Checklist (before finishing)
- [ ] All required sections present and in order (see HTML markers).
- [ ] Every finding has `path:line–line`, evidence (quote or diff), impact, effort, and fix summary.
- [ ] **CROSS-FILE IMPACT** findings are ≤ 3 and include minimal repro + verification steps.
- [ ] Proposed diffs apply cleanly (or explain conflicts).
- [ ] Verification plan includes commands and pass/fail criteria (include a negative test where relevant).
- [ ] YAML tail `machine_readable` contains rubric scores and key findings.
- [ ] Self-Score is written **after** completing the report.

## 6) Handoff and Traceability
- Ensure `.review/reviews/PR_REVIEW_<pr_name>.md` is committed or uploaded as an artifact so it persists with the PR.
- Include links in the PR comment to any artifacts or CI logs used for verification.

---

**Reminder:** Be concise, specific, and patch-oriented. Prioritize security/correctness and runtime breakages first. Provide runnable verification steps.
