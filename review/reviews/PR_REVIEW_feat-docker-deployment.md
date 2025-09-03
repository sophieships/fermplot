<!-- SECTION: Executive Summary -->
1. Executive Summary
- Merge readiness: READY WITH FIXES — mostly sound Dockerization, safer uploads, and improved CSV handling; address 2 small-but-impactful issues before merging.
- Headline risks: (1) Frontend dev proxy hardcodes `backend` host → local dev fails without Docker; (2) Upload API returns unsanitized filename in response (inconsistent with stored metadata).
- Top wins: Non-root containers + healthchecks; upload filename sanitization with env-configurable storage; robust CSV processor with tests; Next.js standalone build + chunking for AG‑Grid; nginx reverse proxy and structured logs.
- Operability: Compose splits dev vs prod cleanly; healthchecks and restarts configured; image layering improved; env vars documented.
- Frontend runtime: Rewrites in place; images unoptimized in dev; chunk splitting for grid libs; error and empty-state handling in charts improved.

<!-- SECTION: Findings Table -->
2. Findings Table
| id    | severity | priority | path:lines                                            | evidence                                                                                                 | impact                                                           | effort | fix summary                                                                 |
|-------|----------|----------|--------------------------------------------------------|----------------------------------------------------------------------------------------------------------|------------------------------------------------------------------|--------|----------------------------------------------------------------------------|
| FE-001 | MED      | SHOULD   | frontend/next.config.ts:16–22                         | Hardcoded `destination: 'http://backend:8000/api/:path*'`                                               | Local dev outside Docker breaks (host `backend` not resolvable). | S      | Use `localhost:8000` in dev; keep `backend:8000` in containerized env.     |
| BE-001 | MED      | SHOULD   | backend/app/api/endpoints/upload.py:77–83             | Returns `filename=file.filename` while storing `safe_name`                                              | Inconsistent client-visible name; trusts client-supplied path.   | S      | Return `safe_name` in API response for consistency and safety.             |
| BE-002 | LOW      | COULD    | backend/app/api/endpoints/upload.py:16–17             | Default `UPLOAD_DIR` is `/app/uploads`; .env.example suggests `./uploads`                                | Direct (non-Docker) runs may lack permission to write `/app`.    | S      | Default to `./uploads`; override via env in containers/Compose.            |
| BE-003 | LOW      | COULD    | backend/app/api/endpoints/upload.py:25                | File type check `endswith(('.csv', '.CSV'))`                                                             | Misses mixed-case (e.g., `.Csv`), easy to widen safely.          | S      | Check `file.filename.lower().endswith('.csv')`.                           |
| OPS-001 | LOW     | COULD    | docker/nginx/nginx.conf                               | No gzip/brotli; basic proxy headers set                                                                  | Slightly larger payloads; not critical.                          | M      | Enable gzip (or brotli) for text assets; keep images untouched.            |

<!-- SECTION: Proposed Diffs -->
3. Proposed Diffs

```diff
diff --git a/frontend/next.config.ts b/frontend/next.config.ts
index 6a2fabc..c1d2def 100644
--- a/frontend/next.config.ts
+++ b/frontend/next.config.ts
@@ -13,12 +13,15 @@ const nextConfig: NextConfig = {
   // Enable compression
   compress: true,
   // Rewrites: proxy frontend /api/* to backend service
   async rewrites() {
-    return [
-      {
-        source: '/api/:path*',
-        destination: 'http://backend:8000/api/:path*',
-      },
-    ];
+    // In dev (local node), proxy to localhost; in containers, use service name
+    const target = isDev
+      ? 'http://localhost:8000'
+      : 'http://backend:8000';
+    return [
+      {
+        source: '/api/:path*',
+        destination: `${target}/api/:path*`,
+      },
+    ];
   },
```

```diff
diff --git a/backend/app/api/endpoints/upload.py b/backend/app/api/endpoints/upload.py
index ed461f4..b9aa777 100644
--- a/backend/app/api/endpoints/upload.py
+++ b/backend/app/api/endpoints/upload.py
@@ -14,7 +14,7 @@ logger = logging.getLogger(__name__)
 router = APIRouter()
 
-UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/app/uploads"))
+UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
 UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
@@
     return FileUploadResponse(
         file_id=file_id,
-        filename=file.filename,
+        filename=safe_name,
         status="completed",
         rows_processed=result['metadata'].get('total_rows', 0),
         columns_detected=result['metadata'].get('original_columns', []),
         time_ranges=time_ranges
     )
@@
-    if not file.filename.endswith(('.csv', '.CSV')):
+    if not file.filename.lower().endswith('.csv'):
         raise HTTPException(400, "Only CSV files are supported")
```

<!-- SECTION: Verification Plan -->
4. Verification Plan

Backend (dev):
- Start backend directly: `cd backend && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000` (requires deps installed)  
- Upload tests:
  - Normal CSV: `curl -F "file=@data/synthetic_data/sample.csv" http://localhost:8000/api/upload`
    - Expect 200 with `filename` equal to base name (sanitized), `rows_processed > 0`.
  - Negative traversal: `curl -F "file=@data/synthetic_data/sample.csv" -F "filename=../../etc/passwd" http://localhost:8000/api/upload`  
    - Client cannot override multipart filename via `-F filename=...`; simulate by renaming local file to `../../etc/passwd.csv`.  
    - Expect storage under `./uploads/<uuid>_passwd.csv` and response `filename: passwd.csv` (no directories).

Backend (compose dev):
- From repo root: `docker compose up -d --build`
- Healthcheck: `docker ps` shows backend healthy, frontend healthy.
- Upload via UI (http://localhost:3000/upload) and verify redirect to analytics.

Frontend (local dev without Docker):
- `cd frontend && npm ci && npm run dev`  
- With FE change (FE-001), `GET /api/data/{file_id}` should hit `http://localhost:8000` and succeed when backend runs locally.  
- Negative test: temporarily stop backend; UI should show friendly error in chart component.

Prod-like (compose prod):
- `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build`
- Verify nginx proxies: `curl -sI http://localhost/api/health` → 200; `curl -sI http://localhost/` → 200.

CSV Processor checks:
- Run unit tests (if Python deps available): `cd backend && pytest -q backend/tests/test_csv_processor.py`
- Spot-check interpolation: `GET /api/data/{file_id}/interpolated?max_points=1000` returns time_grid and series arrays, no exceptions with single-point series.

Pass/Fail Criteria:
- All endpoints return 2xx under normal flows; error states render user-friendly messages in UI.
- Uploaded file stored under configured directory; no writing outside dir; response filename sanitized.
- Local dev FE calls succeed against `localhost:8000` without Docker; containerized dev/prod FE calls succeed against `backend:8000` via network.

<!-- SECTION: Operability / DevOps Notes -->
5. Operability/DevOps Notes
- Containers: run as non-root; healthchecks present; restart policies set (on-failure in dev, unless-stopped in prod).
- Config: Key envs surfaced; consider aligning default `UPLOAD_DIR` to relative path for direct runs (proposed).
- Observability: Nginx logs structured; consider enabling gzip (CSS/JS/JSON) for prod.
- Builds: Frontend multi-stage with standalone output; backend caches requirements; images versioned via `IMAGE_TAG`.

<!-- SECTION: Frontend Runtime Checks -->
6. Frontend Runtime Checks
- Rewrites: With FE-001, dev targets `localhost`, prod targets `backend` service; avoids 502s in local non-Docker dev.
- Images: Dev unoptimized to reduce friction; prod uses Next image pipeline by default.
- Chunking: AG‑Grid isolated into its own chunk; vendor split present.
- Errors: Chart and analysis components handle loading/error/empty states.

<!-- SECTION: Docs / Changelog Snippets -->
7. Docs/Changelog Snippets
- CHANGELOG: Fix frontend dev proxy to support local backend (`localhost:8000`) and keep container networking in prod.
- Backend: Return sanitized filename in upload response; default `UPLOAD_DIR` to `./uploads` (override in Compose).

<!-- SECTION: Assumptions & Follow-ups -->
8. Assumptions & Follow-ups
- Assumption: Local developers may run frontend without Docker; FE-001 addresses runtime failure in that scenario.
- Follow-up: Consider gzip in nginx; add basic CI to run backend unit tests (CSV processor) and frontend lint/test.

<!-- SECTION: Rubric Self-Score -->
9. Rubric Self-Score (0–5 each)
- Security & Correctness: 4 — Caught upload response inconsistency; validated traversal mitigation; proposed safer defaults.
- Actionability & Specificity: 5 — Unified diffs and exact line citations with verification steps.
- Operability/DevOps: 4 — Non-root, healthchecks noted; suggested gzip and default path alignment.
- Frontend Runtime Readiness: 4 — Fixed rewrites for dev/prod parity; reviewed chunking and error states.
- Prioritization & Risk Framing: 5 — Focused on runtime blocker (dev proxy) and consistency in uploads.
- Evidence & Verification Steps: 5 — Provided citations and runnable plans; included negative tests.
- Clarity & Structure: 5 — Followed required format and markers.

<!-- SECTION: Machine-Readable Tail (YAML) -->
```yaml
machine_readable:
  rubric_scores:
    security_correctness: 4
    actionability_specificity: 5
    operability_devops: 4
    frontend_runtime_readiness: 4
    prioritization_risk: 5
    evidence_verification: 5
    clarity_structure: 5
  findings:
    - id: FE-001
      severity: MED
      priority: SHOULD
      path: frontend/next.config.ts
      start_line: 16
      end_line: 22
    - id: BE-001
      severity: MED
      priority: SHOULD
      path: backend/app/api/endpoints/upload.py
      start_line: 77
      end_line: 83
    - id: BE-002
      severity: LOW
      priority: COULD
      path: backend/app/api/endpoints/upload.py
      start_line: 16
      end_line: 17
    - id: BE-003
      severity: LOW
      priority: COULD
      path: backend/app/api/endpoints/upload.py
      start_line: 25
      end_line: 26
```

