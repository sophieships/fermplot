# Security Audit: FermPlot Architecture Roadmap

**Audit Date:** 2026-01-17
**Auditor:** Claude (Opus 4.5)
**Scope:** Comprehensive security review of the unified roadmap (Phases 0-7),
           existing codebase, and planned architectural changes
**Classification:** Internal Development Review

---

## Executive Summary

This security audit evaluates the FermPlot architecture roadmap and current
implementation against security best practices, regulatory compliance
requirements (particularly 21 CFR Part 11), and OWASP guidelines. The analysis
reveals **23 findings** across critical, high, medium, and low severity levels.

### Finding Distribution

| Severity | Count | Immediate Action Required |
|----------|-------|---------------------------|
| Critical | 3     | Yes - Pre-Phase 1         |
| High     | 8     | Yes - Phase 1-2           |
| Medium   | 8     | Phase 2-4                 |
| Low      | 4     | Phase 4+                  |

### Key Risk Areas

1. **Authentication & Authorization**: No access control exists in current implementation
2. **Data Integrity**: Absolute timestamps and provenance metadata are discarded
3. **Audit Trail**: Logging requirements defined but not implemented
4. **Credential Management**: Hardcoded secrets in configuration files
5. **Compliance Readiness**: Part 11 foundations deferred until Phase 7

---

## Critical Findings

### CRIT-01: No Authentication or Authorization

**Current State:**
All API endpoints are publicly accessible without authentication.

**Evidence:**
- `backend/app/main.py:24-29` - Routers included without auth middleware
- `backend/app/api/endpoints/upload.py:49` - Upload endpoint has no auth guard
- `backend/app/api/endpoints/metrics.py` - CRUD operations unrestricted
- No authentication middleware or decorators observed in codebase

**Roadmap Gap:**
Phase 7 introduces RBAC and permissions, but Phases 1-6 operate without access
control. The "admin-first" development strategy (`docs/roadmap/phase_0/governance-notes.md:8`)
explicitly defers authorization.

**Risk:**
- Unauthorized data access and modification
- Metric library tampering (auto-approve, delete canonical metrics)
- Data exfiltration of scientific measurements
- Regulatory non-compliance (Part 11 requires access controls)

**CVSS v3.1 Base Score:** 9.8 (Critical)
**Vector:** AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H

**Recommendation:**
Implement basic authentication **before Phase 1**. Options ranked by effort:

1. **Minimal (1-2 days):** API key authentication via header
   - Add `X-API-Key` header requirement
   - Store hashed keys in database
   - Sufficient for internal/development use

2. **Standard (3-5 days):** JWT-based session authentication
   - Login endpoint with username/password
   - JWT tokens with expiration
   - Refresh token mechanism

3. **Enterprise (2+ weeks):** OAuth2/OIDC integration
   - SSO with corporate identity providers
   - Required for multi-tenant deployment

**Remediation Timeline:** Pre-Phase 1 (blocking)

---

### CRIT-02: Hardcoded Database Credentials in Production Configuration

**Current State:**
Production docker-compose contains plaintext database credentials.

**Evidence:**
```yaml
# docker-compose.prod.yml:48-50
environment:
  - POSTGRES_DB=fermplot
  - POSTGRES_USER=fermplot
  - POSTGRES_PASSWORD=fermplot  # CRITICAL: Hardcoded credential
```

**Risk:**
- Credential exposure in version control history
- Container inspection reveals secrets
- Lateral movement if container is compromised

**CVSS v3.1 Base Score:** 9.1 (Critical)
**Vector:** AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:N

**Recommendation:**
1. Remove hardcoded credentials from all committed files
2. Use Docker secrets or environment file not in version control:
   ```yaml
   environment:
     - POSTGRES_PASSWORD_FILE=/run/secrets/db_password
   secrets:
     db_password:
       file: ./secrets/db_password.txt  # .gitignored
   ```
3. Rotate existing credentials (assume compromised)
4. Add pre-commit hook to scan for credential patterns

**Remediation Timeline:** Immediate (before next deployment)

---

### CRIT-03: Absolute Timestamps Permanently Discarded During Ingestion

**Current State:**
CSV ingestion converts timestamps to relative hours and discards original values.

**Evidence:**
```python
# backend/app/core/csv_processor.py:132-144
# Timestamps converted to hours, originals deleted:
if m['kind'] == 'timestamp' and global_ts_base is not None:
    hours = (m['timestamp'] - global_ts_base).total_seconds() / 3600.0
    m2['time_hours'] = hours
    del m2['timestamp']  # CRITICAL: Original timestamp lost
```

```python
# backend/app/api/endpoints/upload.py:137-140
# Only time_hours stored in database:
db.add(Measurement(
    time_hours=float(m['time_hours']),  # No ts_utc field
    ...
))
```

**Roadmap Acknowledgment:**
`docs/roadmap/unified_review.md:31-47` confirms this as Finding #1 (Critical).

**Risk:**
- Cannot reconstruct absolute measurement times for historical data
- Phase 1 migration requires re-ingestion or NULL `ts_utc` for legacy records
- Audit trail reconstruction impossible for regulatory review
- Multi-run alignment based on absolute time breaks

**CVSS v3.1 Base Score:** 7.5 (High) - Integrity impact
**Compliance Impact:** Part 11 §11.10(e) - Audit trail capability

**Recommendation:**
1. **Immediate (Pre-Phase 1):** Preserve raw timestamp in ingestion
   ```python
   # Add to MeasurementRaw or metadata
   'ts_raw': str(time_cell),
   'ts_utc': ts_py.isoformat() if ts_py else None,
   'time_source': 'csv_timestamp'
   ```

2. **Phase 1:** Implement full time model per `docs/roadmap/phase_0/time-model.md`
   - Add `ts_utc`, `timezone`, `time_source`, `ts_raw` to Measurement model
   - Store `global_ts_base` as run metadata for reconstruction

3. **Migration:** For existing data, document that `ts_utc` cannot be derived
   - Set `time_source = 'unknown'` for legacy records
   - Flag in UI to prevent false confidence

**Remediation Timeline:** Pre-Phase 1 for new ingestion; Phase 1 for migration

---

## High Severity Findings

### HIGH-01: CORS Configuration Overly Permissive

**Current State:**
```python
# backend/app/main.py:16-22
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],  # All methods allowed
    allow_headers=["*"],  # All headers allowed
)
```

**Risk:**
- Combined with `allow_credentials=True`, enables credential theft
- Preflight bypass attacks possible
- Cross-origin request forgery (CORS-based CSRF)

**Recommendation:**
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key"],
)
```

**Remediation Timeline:** Phase 1

---

### HIGH-02: Frontend Bypasses Shared API Client (Schema Validation Skipped)

**Current State:**
Multiple frontend components use direct `fetch()` instead of the typed `apiClient`.

**Evidence:**
```typescript
// frontend/src/features/analytics/hooks/use-bioprocess-data.ts:46
const response = await fetch(`/api/data/${fileId}`);  // No schema validation

// frontend/src/features/upload/components/file-upload.tsx:93-96
const response = await fetch('/api/upload', {
  method: 'POST',
  body: formData,
});  // Bypasses apiClient.upload with Zod validation
```

**Risk:**
- API response changes can cause runtime crashes
- Type confusion vulnerabilities
- No centralized error handling
- Inconsistent retry/timeout behavior

**Recommendation:**
1. Migrate all data fetching to `apiClient`
2. Create Zod schemas for `/api/data/{file_id}` and `/api/upload` responses
3. Add ESLint rule to warn on raw `fetch()` usage

**Remediation Timeline:** Phase 1 (per `docs/roadmap/phase_0/alignment-notes.md:28`)

---

### HIGH-03: Frontend/Backend API Path Mismatch

**Current State:**
Frontend defines endpoints that don't exist on backend.

**Evidence:**
```typescript
// frontend/src/lib/api/endpoints/files.ts:24-29
upload: async (file: File) => {
  return apiClient.upload<UploadResponse>('/files/upload', formData, ...);
  // Backend path: /api/upload (not /files/upload)
}
```

**Per unified_review.md:66-79:**
Backend: `POST /api/upload`
Frontend: `POST /files/upload`

**Risk:**
- Features using placeholder endpoints fail at runtime
- Developer confusion leads to duplicated implementations
- False confidence in API coverage

**Recommendation:**
1. Consolidate to single upload path (`/api/upload`)
2. Remove or clearly mark placeholder endpoints in `files.ts`
3. Generate OpenAPI client from backend spec

**Remediation Timeline:** Phase 0 exit criteria

---

### HIGH-04: Metric Resolution Decisions Not Persisted

**Current State:**
When CSV columns are resolved to canonical metrics, the mapping decision is
stored only in transient upload metadata, not in a durable mapping table.

**Evidence:**
```python
# backend/app/api/endpoints/upload.py:99-101
upload_metadata = dict(result['metadata'])
upload_metadata['resolution_status'] = result.get('resolution_status', {})
# Only stored in JSON metadata, not relational table
```

**Roadmap Acknowledgment:**
`docs/roadmap/unified_review.md:98-113` - Finding #5 (High)

**Risk:**
- Reprocessing same file with updated metric library yields different mappings
- No audit trail for mapping decisions
- Phase 2 replayability goal blocked

**Recommendation:**
1. Create `DataSourceMetricMapping` table:
   ```sql
   CREATE TABLE data_source_metric_mapping (
       id SERIAL PRIMARY KEY,
       data_source_id INTEGER REFERENCES data_sources(id),
       source_column_name TEXT NOT NULL,
       resolved_metric_id INTEGER REFERENCES measurement_types(id),
       resolution_method TEXT,  -- 'exact', 'alias', 'fuzzy', 'auto_created'
       confidence_score FLOAT,
       resolved_at TIMESTAMP WITH TIME ZONE,
       resolved_by TEXT  -- 'system' or user_id
   );
   ```

2. Store mapping at ingestion time
3. Reference mapping in reprocessing to ensure consistency

**Remediation Timeline:** Phase 2 (required for replayability)

---

### HIGH-05: No Rate Limiting on File Upload Endpoint

**Current State:**
The upload endpoint has a 50MB file size limit but no request rate limiting.

**Evidence:**
```python
# backend/app/api/endpoints/upload.py:29
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
# No rate limiting middleware
```

**Risk:**
- Denial of service via rapid large file uploads
- Storage exhaustion attack
- Processing resource exhaustion (pandas parsing)

**Recommendation:**
1. Add rate limiting middleware (slowapi or similar):
   ```python
   from slowapi import Limiter
   limiter = Limiter(key_func=get_remote_address)

   @router.post("/upload")
   @limiter.limit("10/minute")
   async def upload_file(...):
   ```

2. Add concurrent upload limit per session
3. Implement upload queue for processing fairness

**Remediation Timeline:** Phase 2

---

### HIGH-06: File Extension Validation Only (Content-Type Not Verified)

**Current State:**
Upload validation checks filename extension but not actual content type.

**Evidence:**
```python
# backend/app/api/endpoints/upload.py:63-64
if not file.filename.lower().endswith('.csv'):
    raise HTTPException(400, "Only CSV files are supported")
# No MIME type or magic byte verification
```

**Risk:**
- Malicious files uploaded with `.csv` extension
- Polyglot files (valid CSV + embedded payload)
- CSV formula injection if displayed in spreadsheet applications

**Recommendation:**
1. Verify MIME type:
   ```python
   import magic
   content_type = magic.from_buffer(file.file.read(2048), mime=True)
   file.file.seek(0)
   if content_type not in ['text/csv', 'text/plain', 'application/csv']:
       raise HTTPException(400, "Invalid file content type")
   ```

2. Sanitize CSV content for formula injection:
   - Escape cells starting with `=`, `+`, `-`, `@`
   - Document export behavior

**Remediation Timeline:** Phase 1

---

### HIGH-07: Uploaded Files Stored Without Encryption

**Current State:**
Raw CSV files are stored on filesystem without encryption at rest.

**Evidence:**
```python
# backend/app/api/endpoints/upload.py:76-79
file_path = UPLOAD_DIR / f"{file_id}_{safe_name}"
with open(file_path, "wb") as buffer:
    shutil.copyfileobj(file.file, buffer)
```

```yaml
# docker-compose.prod.yml:13-14
volumes:
  - fermplot_uploads:/app/uploads  # Unencrypted volume
```

**Risk:**
- Data exposure if storage volume is compromised
- Scientific data may contain proprietary process information
- Compliance requirement for data protection at rest

**Recommendation:**
1. Use encrypted Docker volumes or filesystem-level encryption
2. For cloud deployments, use provider-managed encryption (e.g., AWS EBS encryption)
3. Consider application-level encryption for sensitive uploads:
   ```python
   from cryptography.fernet import Fernet
   # Encrypt before writing
   ```

**Remediation Timeline:** Phase 3 (Metric Governance includes data protection)

---

### HIGH-08: Audit Log Infrastructure Absent

**Current State:**
Governance notes define audit log requirements, but no implementation exists.

**Evidence:**
```markdown
# docs/roadmap/phase_0/governance-notes.md:19-35
Minimum audit log fields:
- actor_id, action_type, target_type, target_id, timestamp_utc,
  before_value, after_value, rationale

Required behaviors:
- Audit records are append-only.
- Raw data is immutable.
```

No `AuditLog` table or logging infrastructure in current codebase.

**Risk:**
- No forensic capability for security incidents
- Part 11 §11.10(e) non-compliance
- Cannot track who modified metric definitions

**Recommendation:**
1. Create immutable audit log table (Phase 1):
   ```sql
   CREATE TABLE audit_logs (
       id BIGSERIAL PRIMARY KEY,
       event_time TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
       actor_id TEXT NOT NULL DEFAULT 'system',
       action_type TEXT NOT NULL,
       target_type TEXT NOT NULL,
       target_id TEXT,
       before_value JSONB,
       after_value JSONB,
       request_id TEXT,
       ip_address INET,
       user_agent TEXT
   );
   -- No UPDATE or DELETE permissions
   ```

2. Add middleware to capture request context
3. Emit audit events on all mutations

**Remediation Timeline:** Phase 1 (required for admin-first auditability)

---

## Medium Severity Findings

### MED-01: Weak Hash Algorithm for Fallback Metric Codes

**Current State:**
```python
# backend/app/core/csv_processor.py:268-269
digest = hashlib.sha1(column_name.encode("utf-8")).hexdigest()[:8]
fallback_code = f"unknown_{digest}"
```

**Risk:**
- SHA1 has known collision weaknesses
- 8-character truncation significantly increases collision probability
- While not used cryptographically, could cause metric code conflicts

**Recommendation:**
Use SHA256 with longer truncation:
```python
digest = hashlib.sha256(column_name.encode()).hexdigest()[:16]
```

**Remediation Timeline:** Phase 2

---

### MED-02: No HTTPS Configuration in Production Docker Compose

**Current State:**
```yaml
# docker-compose.prod.yml:36-38
ports:
  - "80:80"
  - "3100:80"
# No port 443, no TLS configuration
```

**Risk:**
- Data transmitted in plaintext
- Credential interception on network
- Man-in-the-middle attacks

**Recommendation:**
1. Add TLS termination at nginx:
   ```yaml
   ports:
     - "443:443"
     - "80:80"  # Redirect to HTTPS
   volumes:
     - ./certs:/etc/nginx/certs:ro
   ```

2. Use Let's Encrypt for certificate automation
3. Enforce HTTPS via HSTS headers

**Remediation Timeline:** Before production deployment

---

### MED-03: Unit Normalization Not Enforced

**Current State:**
Values are stored with their source units without conversion.

**Evidence:**
```python
# backend/app/api/endpoints/upload.py:132-135
unit_id = unit_map.get(symbol) if symbol else default_unit_id
# Value stored as-is, no conversion applied
value_numeric=m['value'],
```

**Roadmap Acknowledgment:**
`docs/roadmap/unified_review.md:114-126` - Finding #6 (Medium)

**Risk:**
- Cross-run comparisons with mixed units are misleading
- Scientific conclusions based on incorrect assumptions
- Data quality issues hidden from users

**Recommendation:**
1. Implement unit conversion during normalization (Phase 3)
2. Add UI warning for unnormalized data in multi-run views
3. Store both original and normalized values

**Remediation Timeline:** Phase 3

---

### MED-04: No Input Validation on max_points Query Parameter

**Current State:**
```python
# backend/app/api/endpoints/data.py:74
async def get_interpolated_data(
    file_id: str,
    max_points: int = 1000,  # No upper bound
    ...
):
```

**Risk:**
- Resource exhaustion with very large max_points values
- Memory allocation attacks
- Slow response causing timeouts

**Recommendation:**
```python
from pydantic import Field
from fastapi import Query

async def get_interpolated_data(
    file_id: str,
    max_points: int = Query(default=1000, ge=10, le=10000),
    ...
):
```

**Remediation Timeline:** Phase 1

---

### MED-05: SQL Injection via JSONB Path Query

**Current State:**
```python
# backend/app/api/endpoints/data.py:56-57
.order_by(
    Measurement.measurement_metadata['variable_name'].astext,
    ...
)
```

While SQLAlchemy's JSONB operators are generally safe, complex path
expressions could be vulnerable if user input reaches them.

**Risk:**
- Low likelihood given current code paths
- Future changes might introduce user-controlled paths

**Recommendation:**
- Avoid dynamic JSONB path construction
- Use parameterized queries for any user-influenced filters
- Add integration tests for SQL injection vectors

**Remediation Timeline:** Phase 2 (code review item)

---

### MED-06: Insufficient Error Information Leakage Prevention

**Current State:**
```python
# backend/app/core/csv_processor.py:169-171
except (ValueError, pd.errors.ParserError, KeyError) as e:
    return {
        'success': False,
        'error': str(e),  # Full error message exposed
```

**Risk:**
- Internal paths, stack traces, or data exposed in error messages
- Information disclosure aids attackers

**Recommendation:**
- Log detailed errors server-side
- Return generic messages to clients
- Create error classification system

**Remediation Timeline:** Phase 2

---

### MED-07: No Session Management or Token Rotation

**Current State:**
No authentication exists, so no session management. When authentication is
added, session security must be addressed.

**Roadmap Gap:**
Phase 7 introduces RBAC but doesn't specify session management details.

**Risk:**
- Session fixation if not properly implemented
- Token theft enables persistent unauthorized access

**Recommendation:**
When implementing authentication:
1. Use short-lived access tokens (15 minutes)
2. Implement refresh token rotation
3. Add session invalidation endpoints
4. Bind sessions to client fingerprint (optional)

**Remediation Timeline:** Pre-Phase 1 (with authentication implementation)

---

### MED-08: Phase Sequencing Creates Rework Risk

**Current State:**
Phase 2 implements normalization; Phase 3 introduces unit conversion.

**Evidence:**
```markdown
# docs/roadmap/unified_review.md:143-154
Phase 2 defines a "Normalize" stage
Phase 3 introduces unit conversion and mapping persistence
Normalization logic implemented in Phase 2 is likely to be revisited
```

**Risk:**
- Security controls added in Phase 2 need rework in Phase 3
- Inconsistent validation rules across stages
- Increased testing burden

**Recommendation:**
1. Define normalization interface in Phase 2 with extension points
2. Document expected Phase 3 changes in Phase 2 implementation
3. Use feature flags for unit conversion preview

**Remediation Timeline:** Phase 2 planning

---

## Low Severity Findings

### LOW-01: RunEvent Taxonomy Not Enumerated

**Evidence:**
```markdown
# docs/roadmap/phase_0/domain-contract.md:18
RunEvent examples listed but no canonical enum
```

**Risk:**
- Inconsistent event naming across integrations
- Alignment anchor selection unreliable

**Recommendation:**
Create enum in Phase 1:
```python
class RunEventType(str, Enum):
    INOCULATION = "inoculation"
    INDUCTION = "induction"
    FEED_START = "feed_start"
    HARVEST = "harvest"
    PHASE_CHANGE = "phase_change"
    ALARM = "alarm"
    DEVIATION = "deviation"
```

**Remediation Timeline:** Phase 1

---

### LOW-02: Placeholder Endpoints Create False API Confidence

**Evidence:**
```typescript
// frontend/src/lib/api/endpoints/files.ts - Many endpoints without backend
// /files/upload, /files/validate, /files/templates, /files/import
```

**Risk:**
- Developers assume endpoints work
- Integration tests pass with mocks but fail in production

**Recommendation:**
1. Add `/* @placeholder */` comments
2. Throw `NotImplementedError` in placeholder calls
3. Track in Phase 0 API inventory

**Remediation Timeline:** Phase 0

---

### LOW-03: File Upload Lacks Virus Scanning

**Current State:**
Uploaded files are not scanned for malware.

**Risk:**
- Storage of malicious files
- Potential re-distribution if files are downloadable

**Recommendation:**
1. Integrate ClamAV or cloud-based scanning
2. Quarantine files until scan completes

**Remediation Timeline:** Phase 4 or later

---

### LOW-04: No Content Security Policy Headers

**Current State:**
Frontend responses don't include CSP headers.

**Risk:**
- XSS attacks not mitigated at browser level
- Script injection via third-party resources

**Recommendation:**
Add CSP headers in nginx or Next.js:
```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
```

**Remediation Timeline:** Phase 2

---

## Compliance Gap Analysis (21 CFR Part 11)

The roadmap targets Part 11 readiness in Phase 7. This analysis maps current
gaps to specific regulatory requirements:

| Requirement | Section | Current State | Roadmap Phase | Gap |
|-------------|---------|---------------|---------------|-----|
| Access controls | §11.10(d) | Missing | Phase 7 | CRIT-01 |
| Audit trail | §11.10(e) | Missing | Phase 4/7 | HIGH-08 |
| Authority checks | §11.10(g) | Missing | Phase 7 | CRIT-01 |
| Device checks | §11.10(h) | N/A | N/A | - |
| E-signatures | §11.100 | Missing | Phase 7 | Roadmap covers |
| Signature linking | §11.70 | Missing | Phase 7 | Roadmap covers |
| System documentation | §11.10(k) | Partial | Phase 0 | Roadmap covers |
| Retention of records | §11.10(c) | Partial | Phase 2 | HIGH-04 |

**Recommendation:**
Accelerate audit trail implementation (HIGH-08) to Phase 1. Access controls
(CRIT-01) should be implemented pre-Phase 1. E-signatures and full RBAC can
remain in Phase 7.

---

## Attack Surface Summary

### External Attack Surface

| Component | Exposure | Current Controls | Recommended Controls |
|-----------|----------|------------------|---------------------|
| Frontend (Next.js) | Public | CORS | Auth, CSP, rate limiting |
| Backend API | Public | File size limit | Auth, rate limiting, input validation |
| Database | Internal | Docker network | Encrypted connections, strong passwords |
| File Storage | Internal | Directory isolation | Encryption at rest, access logging |

### Internal Attack Surface

| Component | Trust Boundary | Risk |
|-----------|----------------|------|
| CSV Parser | User-supplied input | Formula injection, resource exhaustion |
| Metric Resolver | Auto-creation | Namespace pollution |
| Admin Operations | Unbounded authority | No audit trail |

---

## Security Architecture Recommendations

### Phase 0 (Immediate)

1. **Rotate compromised credentials** (CRIT-02)
   - Generate new database password
   - Update docker-compose to use secrets
   - Never commit credentials

2. **Document security requirements**
   - Add `docs/roadmap/phase_0/security-requirements.md`
   - Define authentication strategy

### Phase 1 (Domain Model Expansion)

1. **Implement authentication** (CRIT-01)
   - API key minimum; JWT preferred
   - Protect all mutating endpoints

2. **Preserve timestamps** (CRIT-03)
   - Store `ts_utc` during ingestion
   - Add time model fields to Measurement

3. **Create audit log table** (HIGH-08)
   - Immutable append-only design
   - Capture all metric and data changes

4. **Fix CORS and rate limiting** (HIGH-01, HIGH-05)
   - Restrict methods/headers
   - Add slowapi middleware

### Phase 2 (Staged Ingestion)

1. **Persist metric mappings** (HIGH-04)
   - DataSourceMetricMapping table
   - Enable replayability

2. **Validate file content** (HIGH-06)
   - MIME type verification
   - Formula injection prevention

3. **Add input validation** (MED-04)
   - Parameter bounds on all endpoints
   - Centralized validation middleware

### Phase 3+

1. **Encrypt stored files** (HIGH-07)
2. **Unit normalization with audit** (MED-03)
3. **Full Part 11 audit trail** (Phase 4/7)

---

## Testing Recommendations

### Security Testing Checklist

- [ ] Authentication bypass attempts on all endpoints
- [ ] SQL injection via API parameters and JSONB queries
- [ ] CSV injection with formula payloads
- [ ] Large file upload stress testing
- [ ] CORS preflight abuse testing
- [ ] Rate limiting effectiveness
- [ ] Session management testing (when implemented)

### Automated Security Scanning

1. **Static Analysis:** Add `bandit` to backend CI
   ```bash
   pip install bandit
   bandit -r backend/app -ll
   ```

2. **Dependency Scanning:** Add `safety` or `pip-audit`
   ```bash
   pip-audit --requirement backend/requirements.base.txt
   ```

3. **Frontend Scanning:** Add `npm audit` or `snyk`
   ```bash
   bun audit
   ```

4. **Container Scanning:** Add Trivy to CI
   ```bash
   trivy image fermplot-backend:prod
   ```

---

## Appendix A: File Evidence Index

| File | Line(s) | Finding(s) |
|------|---------|------------|
| `backend/app/main.py` | 16-22 | HIGH-01 |
| `backend/app/main.py` | 24-29 | CRIT-01 |
| `backend/app/core/csv_processor.py` | 132-144 | CRIT-03 |
| `backend/app/core/csv_processor.py` | 268-269 | MED-01 |
| `backend/app/api/endpoints/upload.py` | 29 | HIGH-05 |
| `backend/app/api/endpoints/upload.py` | 63-64 | HIGH-06 |
| `backend/app/api/endpoints/upload.py` | 76-79 | HIGH-07 |
| `backend/app/api/endpoints/upload.py` | 99-101 | HIGH-04 |
| `backend/app/api/endpoints/data.py` | 56-57 | MED-05 |
| `backend/app/api/endpoints/data.py` | 74 | MED-04 |
| `frontend/src/features/analytics/hooks/use-bioprocess-data.ts` | 46 | HIGH-02 |
| `frontend/src/features/upload/components/file-upload.tsx` | 93 | HIGH-02 |
| `frontend/src/lib/api/endpoints/files.ts` | 24-29 | HIGH-03 |
| `docker-compose.prod.yml` | 36-38 | MED-02 |
| `docker-compose.prod.yml` | 48-50 | CRIT-02 |
| `docs/roadmap/phase_0/governance-notes.md` | 8 | CRIT-01 |
| `docs/roadmap/phase_0/governance-notes.md` | 19-35 | HIGH-08 |
| `docs/roadmap/unified_review.md` | 31-47 | CRIT-03 |
| `docs/roadmap/unified_review.md` | 98-113 | HIGH-04 |
| `docs/roadmap/unified_review.md` | 114-126 | MED-03 |
| `docs/roadmap/unified_review.md` | 143-154 | MED-08 |
| `docs/roadmap/phase_0/domain-contract.md` | 18 | LOW-01 |

---

## Appendix B: Remediation Priority Matrix

| Finding | Severity | Effort | Impact | Priority Score |
|---------|----------|--------|--------|----------------|
| CRIT-02 | Critical | Low | High | **P0** |
| CRIT-01 | Critical | Medium | High | **P0** |
| CRIT-03 | Critical | Medium | High | **P0** |
| HIGH-08 | High | Medium | High | **P1** |
| HIGH-01 | High | Low | Medium | **P1** |
| HIGH-05 | High | Low | Medium | **P1** |
| HIGH-06 | High | Low | Medium | **P1** |
| HIGH-02 | High | Medium | Medium | **P2** |
| HIGH-03 | High | Low | Medium | **P2** |
| HIGH-04 | High | Medium | High | **P2** |
| HIGH-07 | High | Medium | Medium | **P2** |
| MED-* | Medium | Varies | Medium | **P3** |
| LOW-* | Low | Low | Low | **P4** |

---

## Document History

| Version | Date | Author | Changes |
|---------|------|--------|---------|
| 1.0 | 2026-01-17 | Claude (Opus 4.5) | Initial security audit |

---

*This security audit is provided for development planning purposes. A formal
security assessment by qualified personnel is recommended before production
deployment, particularly for systems requiring regulatory compliance.*
