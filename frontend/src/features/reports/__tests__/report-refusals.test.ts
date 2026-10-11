import { describe, expect, it } from 'vitest';
import { refusalMessage as artifactRefusal } from '@/features/artifacts/lib/artifact-refusals';
import { refusalMessage as boardRefusal } from '@/features/boards/lib/board-display';
import { APIError } from '@/lib/api/errors';
import { reportRefusal } from '../lib/report-refusals';

// Codes and statuses are the refusals asserted by test_report_publication_api.py
// and test_report_exports_api.py, with source-unverified specified by the locked contract.
describe('report refusals', () => {
  it.each([
    [409, 'publication_inputs_changed', 'Reload the board and review every item again'],
    [409, 'publication_item_empty', 'no retained points, or a KPI has no eligible result'],
    [
      409,
      'publication_items_incoherent',
      'different revisions of a shared run, experiment, response specification or catalogue',
    ],
    [409, 'publication_source_unverified', 'has no checksum'],
    [
      403,
      'human_publisher_required',
      'Only a person using their own scientist session can publish',
    ],
    [503, 'capability_unavailable', 'Reports are not available in this workspace'],
    [409, 'publication_pin_mismatch', 'no longer match what you reviewed'],
    [409, 'publication_artifact_archived', 'An artifact on this board is archived'],
    [409, 'publication_definition_not_current', 'saved from an older definition'],
    [409, 'publication_item_unsupported', 'cannot display an item on this board'],
    [409, 'publication_citation_unresolved', 'Rebind and review the narrative'],
    [413, 'publication_too_large', '24 chart panels, 96,000 retained points or 16 MiB'],
    [412, 'precondition_failed', 'board changed since it was reviewed'],
    [428, 'precondition_required', 'required revision was not sent'],
    [503, 'export_unavailable', 'no healthy compatible export worker'],
    [403, 'export_human_session_required', 'technician session'],
    [404, 'not_found', 'unavailable in this workspace'],
  ])('%i %s explains the refusal', (status, code, words) => {
    expect(reportRefusal(new APIError(status, 'Refused', { detail: { code } }))).toContain(words);
  });
});

it.each([
  [
    409,
    'idempotency_key_mismatch',
    'This request no longer matches the one first sent. Start a new command.',
  ],
  [
    428,
    'precondition_required',
    'The required revision was not sent. Reload the current state and review it before trying again.',
  ],
  [409, 'command_busy', 'Another command is still running. Try again in a moment.'],
  [404, 'not_found', 'This resource is unavailable in this workspace.'],
])('uses the same neutral text for %i %s across evidence commands', (status, code, message) => {
  const error = new APIError(status, 'Refused', { detail: { code } });
  expect(artifactRefusal(error, 'Fallback')).toBe(message);
  expect(boardRefusal(error, 'Fallback')).toBe(message);
  expect(reportRefusal(error)).toBe(message);
});

it('keeps lane metadata validation and contextual not-found overrides', () => {
  expect(
    artifactRefusal(
      new APIError(409, 'Refused', {
        detail: {
          code: 'command_busy',
          refusals: [{ limit: 'payload_bytes', requested: '4', allowed: 3 }],
        },
      }),
      'Fallback'
    )
  ).toBe('Fallback');
  expect(
    boardRefusal(
      new APIError(409, 'Refused', {
        detail: { code: 'command_busy', slots: [42] },
      }),
      'Fallback'
    )
  ).toBe('Fallback');
  expect(
    boardRefusal(new APIError(404, 'Not Found'), 'Fallback', 'This selection is unavailable.')
  ).toBe('This selection is unavailable.');
});
