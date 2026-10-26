import { describe, expect, it } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { mappingWriteError, unitlessReviewError } from '../lib/metric-mapping-write';

function refusal(status: number, code: string, message: string) {
  return new APIError(status, 'Refused', { detail: { code, message } });
}

describe('metric mapping refusals', () => {
  it.each([
    ['metric_not_found', 'This metric is not in the active catalogue. Choose another metric.'],
    ['unit_not_found', 'This unit is not in the unit catalogue. Choose another unit.'],
    ['mapping_unresolved', 'Assign a metric to this column before confirming it.'],
  ])('names %s by its code, not the server wording', (code, text) => {
    expect(mappingWriteError(refusal(422, code, 'server wording'))).toBe(text);
  });

  it('shows the server reason for a code it does not know', () => {
    expect(mappingWriteError(refusal(422, 'something_new', 'Server reason'))).toBe(
      'Server reason'
    );
  });

  it('names a busy unitless confirmation', () => {
    expect(unitlessReviewError(new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })))
      .toBe('Another command is still running. Try again in a moment.');
  });
});
