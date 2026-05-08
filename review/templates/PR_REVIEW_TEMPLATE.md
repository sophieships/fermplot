# PR Review Template

## Role
Act as a senior engineer performing a **production-readiness PR review** for **FermPlot – Bioprocess Data Analysis Platform**. Optimize for **security & correctness**, **actionability & specificity**, **operability/DevOps**, and **frontend runtime readiness** where applicable.

## Objectives
- Decide whether this PR is **safe to merge and deploy today**.
- Produce **patch-ready diffs**, **clear priorities**, and a **verification plan** that another engineer can run end-to-end.

## Context (fill if known)
- Stack: Frontend — Next.js 15 (TypeScript, App Router) with Tailwind CSS and shadcn/ui; charts via Apache ECharts; data grid via AG Grid Community. Backend — FastAPI (Python 3.13+) with SQLAlchemy/Pydantic and PostgreSQL. Containerization via Docker/Compose; Nginx proxy used in production Compose. CI runs frontend, backend, docs, and Docker workflows in `.github/workflows/`.
- Services & ports: Frontend `:3100`, backend direct local `:8000`, backend Docker dev host port `:8100`, Nginx `:80`.
- API proxy: Next.js rewrite proxies `/api/*` → `http://backend:8000/api/*` (see `frontend/next.config.ts`). CORS origins set via `ALLOWED_ORIGINS` (default includes `http://localhost:3100`).
- Key env vars: `DATABASE_URL`, `UPLOAD_STORAGE_DIR`, `ALLOWED_ORIGINS`, `AUTH_MODE`, `API_KEY_HASH`, `DEV_API_KEY`, `NODE_ENV`, `NEXT_TELEMETRY_DISABLED`.
- Frontend commands (Bun recommended, npm as fallback):
  - `cd frontend && bun install`, `bun run lint`, `bun run build`, `bun run start`.
  - Tests: `bun run test` (watch), `bun run test:run` (CI), `bun run test:ui` (UI), performance: `bun run perf`, `bun run perf:dev`, `bun run perf:compare`.
- Backend commands:
  - Local via Compose (dev): from repo root `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d backend` (reload) or `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d` (full dev stack).
  - Prod-like: `docker compose -f docker-compose.base.yml -f docker-compose.prod.yml up -d --build`.
  - Direct (if not using Docker): `cd backend && uv sync && uv run alembic upgrade head && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000`.
- Healthchecks: `/health` on backend; frontend container healthcheck hits `/`.
- Data directories: Named volumes `fermplot_data` and `fermplot_uploads` in Compose; ensure writable in container.

## Review Method
- Inspect all changed files/commits in the PR.
- Prioritize **security/correctness** and **runtime breakages** first; then operability and performance.
- Prefer **small, high-impact fixes**; justify heavier refactors.
- Cite evidence for **every** finding (exact file path and line range, quote or diff hunk), and supply runnable verification steps.

## Scope & Evidence Policy
- Do **not** invent files, code, or paths.
- You may reference repository files **outside the PR diff** **only** for **CROSS-FILE IMPACT** analysis:
  - Provide exact `path:line–line`.
  - Include a **minimal repro** (call graph or data flow) and **verification steps**.
  - Focus on highest-severity items; include **up to 3** cross-file findings at severity ≥ MED unless strictly necessary.
- Mark uncertainties as **ASSUMPTION** and give the fastest way to confirm or falsify them.

## Output Format (use these exact sections and order; include HTML section markers)
<!-- SECTION: Executive Summary -->
1. **Executive Summary** (3–6 bullets: merge readiness, headline risks, top wins)

<!-- SECTION: Findings Table -->
2. **Findings Table** (one row per issue)  
   Columns: `id` • `severity` (CRITICAL/HIGH/MED/LOW) • `priority` (MUST/SHOULD/COULD) • `path:lines` • **evidence** (quote/diff) • **impact** • **effort** (S/M/L) • **fix summary**  
   - Tag cross-file items with **CROSS-FILE IMPACT**.

<!-- SECTION: Proposed Diffs -->
3. **Proposed Diffs**  
   Provide **unified diffs** (`diff --git …`) or exact code blocks for each MUST/SHOULD finding.

<!-- SECTION: Verification Plan -->
4. **Verification Plan**  
   Step-by-step commands, sample requests/responses, expected logs/metrics, healthcheck behavior, negative tests, and pass/fail criteria.

<!-- SECTION: Operability / DevOps Notes -->
5. **Operability/DevOps Notes**  
   Image/build caching, non-root user, healthchecks, restart policy, env/config hygiene, logging/observability.

<!-- SECTION: Frontend Runtime Checks -->
6. **Frontend Runtime Checks** (if applicable)  
   Rewrites/proxy vs `NEXT_PUBLIC_*`, CORS via env, image optimization, chunking rules, error/retry flows.

<!-- SECTION: Docs / Changelog Snippets -->
7. **Docs/Changelog Snippets**  
   Ready-to-paste updates for README/ops docs.

<!-- SECTION: Assumptions & Follow-ups -->
8. **Assumptions & Follow-ups**  
   List uncertainties and the minimal checks to resolve them.

<!-- SECTION: Rubric Self-Score -->
9. **Rubric Self-Score (0–5 each)** — *write this section **after** completing all previous sections*  
   - Security & Correctness  
   - Actionability & Specificity  
   - Operability/DevOps  
   - Frontend Runtime Readiness (N/A if not applicable)  
   - Prioritization & Risk Framing  
   - Evidence & Verification Steps  
   - Clarity & Structure

<!-- SECTION: Machine-Readable Tail (YAML) -->
10. **Machine-Readable Tail (YAML)**  
   Append a YAML block named `machine_readable` capturing the rubric scores and key findings (see example).

## Examples (reference only; keep them short in your output)

**Findings Table — example row**
```
| id     | severity | priority | path:lines                              | evidence                                                                                           | impact                                  | effort | fix summary                                   |
| AG-001 | HIGH     | MUST     | backend/upload.py:118–134 (PR)          | `dest = os.path.join(UPLOAD_DIR, file.filename)` uses raw filename → path traversal possible        | Write outside upload dir; potential RCE | S      | Use `Path(file.filename).name`; join safely.  |
|        |          |          | backend/config.py:22–36 (CROSS-FILE)    | Defaults to `/` when `UPLOAD_DIR` unset → unsafe base path                                         |                                          |        | Default to `/app/uploads`; validate exists.   |
```

**Proposed unified diff — example**
```diff
diff --git a/backend/upload.py b/backend/upload.py
index 1f2e3d4..5a6b7c8 100644
--- a/backend/upload.py
+++ b/backend/upload.py
@@ -118,7 +118,11 @@ def handle_upload(file: UploadFile):
-    dest = os.path.join(UPLOAD_DIR, file.filename)
+    from pathlib import Path
+    safe_name = Path(file.filename).name
+    dest_dir = Path(UPLOAD_DIR)
+    dest_dir.mkdir(parents=True, exist_ok=True)
+    dest = str(dest_dir / safe_name)
     with open(dest, "wb") as f:
         shutil.copyfileobj(file.file, f)
```

**Verification plan — example**
```
### AG-001 (Upload sanitization)
1) Start: `docker compose up -d backend`
2) POST `/api/upload` with filename `"../../etc/passwd"` → expect 400 **or** storage only under `/app/uploads/passwd`.
3) Assert no files outside `/app/uploads`: `docker exec backend find / -name passwd | grep uploads`
4) Negative test: normal upload succeeds; checksum matches.
```

**Self-score snippet — example**
```
### Rubric Self-Score (0–5)
- Security & Correctness: 5 — Found path traversal; fixed with safe join and default dir.
- Actionability & Specificity: 5 — Provided unified diffs and exact citations.
- Operability/DevOps: 4 — Suggested non-root/healthcheck updates; no perf profiling yet.
- Frontend Runtime Readiness: N/A — Backend-only PR.
- Prioritization & Risk: 5 — MUST item with clear impact and effort.
- Evidence & Verification: 5 — Citations + runnable checks.
- Clarity & Structure: 5 — Followed required format.
```

**Machine-Readable Tail (YAML) — example**
```yaml
machine_readable:
  rubric_scores:
    security_correctness: 5
    actionability_specificity: 5
    operability_devops: 4
    frontend_runtime_readiness: null
    prioritization_risk: 5
    evidence_verification: 5
    clarity_structure: 5
  findings:
    - id: AG-001
      severity: HIGH
      priority: MUST
      path: backend/upload.py
      start_line: 118
      end_line: 134
      cross_file:
        path: backend/config.py
        start_line: 22
        end_line: 36
```

## Deliverable
Return only the Markdown report with the HTML section markers, followed by the YAML tail. Do **not** include private chain-of-thought; use evidence snippets instead.
