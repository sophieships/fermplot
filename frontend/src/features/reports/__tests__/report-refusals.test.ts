import { describe, expect, it } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { reportRefusal } from '../lib/report-refusals';

// Codes and statuses are the refusals asserted by test_report_publication_api.py
// and test_report_exports_api.py, with source-unverified specified by the locked contract.
describe('report refusals', () => {
  it.each([
    [409, 'publication_inputs_changed', 'Reload the board and re-review every item'],
    [409, 'publication_item_empty', 'no retained points, or a KPI has no eligible result'],
    [
      409,
      'publication_items_incoherent',
      'different revisions of a shared run, study, response specification or catalogue',
    ],
    [409, 'publication_source_unverified', 'no retained checksum'],
    [
      403,
      'human_publisher_required',
      'Only a person using their own scientist session can publish',
    ],
    [503, 'capability_unavailable', 'Reports are not available in this workspace'],
    [409, 'publication_pin_mismatch', 'no longer match every item'],
    [409, 'publication_artifact_archived', 'An artifact on this board is archived'],
    [409, 'publication_definition_not_current', 'pins an older definition'],
    [409, 'publication_item_unsupported', 'unsupported payload or renderer'],
    [409, 'publication_citation_unresolved', 'Rebind and review the narrative'],
    [413, 'publication_too_large', '24 chart panels, 96,000 retained points or 16 MiB'],
    [412, 'precondition_failed', 'board changed since it was reviewed'],
    [428, 'precondition_required', 'board revision was not sent'],
    [503, 'export_unavailable', 'no healthy compatible export worker'],
    [403, 'export_human_session_required', 'technician session'],
    [404, 'not_found', 'not visible in this workspace'],
  ])('%i %s explains the refusal', (status, code, words) => {
    expect(reportRefusal(new APIError(status, 'Refused', { detail: { code } }))).toContain(words);
  });
});
