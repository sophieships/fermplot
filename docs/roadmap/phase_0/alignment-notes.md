# Alignment Notes (Phase 0)

Purpose: capture practical alignment steps to remove ambiguity between frontend
and backend contracts.

## Current Misalignments

1) Placeholder endpoints exist in frontend without backend support:
   - Analytics, bioprocess, files, equipment.

2) Some data fetching bypasses the shared API client:
   - Direct fetches used in analytics data hooks.

3) API naming drift:
   - Some frontend endpoints assume `/files/*`, while backend exposes `/upload`.

## Alignment Actions

Short-term (Phase 0):
- Document placeholders in `api-inventory.md`.
- Add notes in frontend modules indicating "planned".
- Avoid adding new frontend dependencies on unimplemented endpoints.

Medium-term (Phase 1+):
- Align naming conventions:
  - Prefer `/runs` or `/data` for run-centric APIs.
  - Deprecate file-centric paths once Run model exists.
- Update analytics hooks to use shared API client.
- Consolidate file upload into a single API contract.

## API Client Usage Guidance

Recommended:
- Use `apiClient` for all JSON APIs.
- Use `apiClient.upload` for multipart where possible.

Acceptable exceptions:
- Direct fetch where streaming or special browser behavior is required.

## Documentation Updates

Phase 0 outputs should include:
- `api-inventory.md` as the authoritative list.
- A short paragraph in the roadmap referencing the inventory.
