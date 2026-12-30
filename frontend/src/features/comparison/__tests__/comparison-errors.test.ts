import { describe, expect, it } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { formatComparisonError, formatStrictComparisonError } from '../lib/comparison-errors';

describe('formatComparisonError', () => {
  const apiError = (status: number, body: unknown) => new APIError(status, 'Not Found', body);

  it('humanises a bare code rather than claiming a compatibility failure', () => {
    expect(
      formatComparisonError(apiError(404, { detail: { code: 'comparison_runs_not_found' } }))
    ).toBe('Comparison runs not found');
  });

  it('keeps the strict payload’s own message and its warnings', () => {
    expect(
      formatComparisonError(
        apiError(422, {
          detail: {
            message: 'Comparison compatibility check failed',
            warnings: [{ code: 'unit_mismatch', message: "Metric 'titer' has multiple units" }],
          },
        })
      )
    ).toBe(
      "Comparison compatibility check failed: unit_mismatch: Metric 'titer' has multiple units"
    );
  });

  it('names a validation array as a bad request, not a compatibility failure', () => {
    expect(
      formatComparisonError(
        apiError(422, {
          detail: [
            {
              loc: ['body', 'run_ids'],
              msg: 'List should have at least 2 items',
              type: 'too_short',
            },
            { code: 'max_points_per_series', msg: 'Input should be less than 20000' },
          ],
        })
      )
    ).toBe(
      'Invalid comparison request: List should have at least 2 items; ' +
        'max_points_per_series: Input should be less than 20000'
    );
  });

  it('declines an array it cannot read a single word out of', () => {
    expect(
      formatStrictComparisonError(apiError(422, { detail: [{ loc: ['body'] }, 42, null] }))
    ).toBeNull();
  });
});
