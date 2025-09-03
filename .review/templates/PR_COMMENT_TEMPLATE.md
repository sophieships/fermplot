# PR Comment Template (Summary + Details)

> Use this in a single top-level PR comment. Keep it concise; link to the full report in `.review/reviews/PR_REVIEW_<pr_name>.md`.

**PR Review — Summary**
- Merge readiness: [READY / NOT READY / READY WITH FIXES]
- Headline risks: [1–3 bullets]
- Top wins: [1–3 bullets]
- Next actions (MUST first): [short list with owners if known]

**Full report:** link to `.review/reviews/PR_REVIEW_<pr_name>.md` in the repo

<details>
  <summary>Key Findings (collapsed)</summary>

  - See **Findings Table** and **Proposed Diffs** in the full report.
  - MUST/HIGH items are prioritized. For each, consider adding inline comments at the exact `path:line` in the PR diff.

</details>

_Notes:_
- Inline code suggestions are encouraged for small fixes.
- The full report includes a machine-readable YAML tail for automation and metrics.
