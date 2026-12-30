import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { components } from '@/lib/api/generated/openapi';
import { PreparedCellSchema, PreparedEvidenceSchema } from '@/lib/validation/prepared-study.schema';
import { RetainedScalarResultSchema } from '@/lib/validation/retained-response-result.schema';
import { RateEvidence } from '../components/rate-evidence';
import { previewRefusal } from '../lib/preview-display';
import { cell, ids, scalarResult } from './study-results-fixtures';

const legacy = cell();
const rate = {
  approval: {
    fit: 'log_linear' as const,
    input_basis: { unit_id: ids.unit, dimensionless: false },
    output_unit_id: ids.secondResponse,
    rationale: 'Reviewed ratio-scale basis.',
  },
  relation: { output_unit_id: ids.secondResponse, numerator_unit_id: null },
};
const scalar = RetainedScalarResultSchema.parse({
  ...legacy.scalar,
  method: 'rate:v1',
  accounting: { ...scalarResult().accounting, included: 3, nonpositive: 2 },
  fit: {
    n: 3,
    r_squared: 4 / 7,
    r_squared_reason: null,
    actual_start_hours: 0,
    actual_end_hours: 3,
  },
});

describe('retained rate evidence', () => {
  it('preserves rate evidence and historical absence through shared prepared readers', () => {
    expect(PreparedCellSchema.parse(legacy)).toEqual(legacy);
    expect(RetainedScalarResultSchema.parse(legacy.scalar)).not.toHaveProperty('fit');
    expect(RetainedScalarResultSchema.parse(legacy.scalar).accounting).not.toHaveProperty(
      'nonpositive'
    );
    expect(PreparedEvidenceSchema.parse(legacy.evidence)).not.toHaveProperty('rate');
    const current = {
      ...legacy,
      method: 'rate:v1',
      scalar,
      evidence: { ...legacy.evidence, rate, resolver_exclusions: { log_unit_incompatible: 4 } },
    };
    expect(PreparedCellSchema.parse(current)).toEqual(current);
    expect(
      RetainedScalarResultSchema.safeParse({ ...scalar, fit: { ...scalar.fit, n: 2 } }).success
    ).toBe(false);
    expect(
      RetainedScalarResultSchema.safeParse({ ...scalar, fit: { ...scalar.fit, r_squared: 2 } })
        .success
    ).toBe(false);
    expect(
      RetainedScalarResultSchema.safeParse({
        ...scalar,
        reason: 'insufficient_rate_observations',
        outcome: 'missing',
        value: null,
      }).success
    ).toBe(true);
    expect(
      RetainedScalarResultSchema.safeParse({
        ...scalar,
        reason: 'degenerate_rate_time',
        outcome: 'incompatible',
        value: null,
      }).success
    ).toBe(true);
  });

  it('shows recorded n, R², actual native bounds and distinguishes undefined from unrecorded', () => {
    const view = render(<RateEvidence scalar={scalar} rate={rate} units={[]} />);
    expect(screen.getByText('0.5714285714285714')).toBeVisible();
    expect(screen.getByText('0 h to 3 h (native time)')).toBeVisible();
    expect(screen.getByText('Natural-log linear')).toBeVisible();
    view.rerender(
      <RateEvidence
        scalar={{
          ...scalar,
          fit: { ...scalar.fit!, r_squared: null, r_squared_reason: 'constant_response' },
        }}
        rate={rate}
        units={[]}
      />
    );
    expect(screen.getByText('Undefined — constant response')).toBeVisible();
    view.rerender(<RateEvidence scalar={{ ...scalar, fit: undefined }} units={[]} />);
    expect(screen.getAllByText('Not recorded')).toHaveLength(6);
    expect(screen.queryByText('0')).not.toBeInTheDocument();
  });

  it('shows the 95% half-width, or why the standard error is withheld', () => {
    const uncertain = RetainedScalarResultSchema.parse({
      ...scalar,
      evaluator_version: 2,
      fit: {
        ...scalar.fit,
        standard_error: 0.25,
        degrees_of_freedom: 1,
        residual_autocorrelation: -9 / 14,
        standard_error_reason: null,
      },
    });
    const view = render(
      <RateEvidence
        scalar={uncertain}
        rate={rate}
        units={[]}
        interval={{ interval_low: -2.75, interval_high: 3.5 }}
      />
    );
    expect(screen.getByText('± 3.13 (95%)')).toBeVisible();
    const withheld = {
      ...uncertain,
      fit: {
        ...uncertain.fit!,
        standard_error: null,
        standard_error_reason: 'autocorrelated_residuals' as const,
      },
    };
    expect(RetainedScalarResultSchema.safeParse(withheld).success).toBe(true);
    view.rerender(
      <RateEvidence
        scalar={withheld}
        rate={rate}
        units={[]}
        interval={{ interval_low: null, interval_high: null }}
      />
    );
    expect(screen.getByText('Withheld — autocorrelated residuals')).toBeVisible();
    expect(
      RetainedScalarResultSchema.safeParse({ ...uncertain, evaluator_version: 1 }).success
    ).toBe(false);
    expect(
      RetainedScalarResultSchema.safeParse({ ...uncertain, evaluator_version: 3 }).success
    ).toBe(true);
    expect(
      RetainedScalarResultSchema.safeParse({
        ...uncertain,
        fit: { ...uncertain.fit, standard_error: null },
      }).success
    ).toBe(false);
    const current = { ...legacy, method: 'rate:v1', scalar: uncertain };
    const read = { ...current, rate_interval: { interval_low: -2.75, interval_high: 3.5 } };
    expect(PreparedCellSchema.parse(read)).toEqual(read);
  });

  it('names unknown fit diagnostic reasons without assigning a cause', () => {
    type Fit = components['schemas']['RetainedRateFit'];
    const fit: Fit = {
      n: 3,
      actual_start_hours: 0,
      actual_end_hours: 3,
      r_squared: null,
      r_squared_reason: 'future_r_squared_reason' as Fit['r_squared_reason'],
      standard_error: null,
      degrees_of_freedom: 1,
      residual_autocorrelation: null,
      standard_error_reason: 'future_error_reason' as Fit['standard_error_reason'],
    };
    render(<RateEvidence scalar={{ ...scalar, fit }} rate={rate} units={[]} />);
    expect(screen.getByText('Undefined — reason unavailable')).toBeVisible();
    expect(screen.getByText('Withheld — reason unavailable')).toBeVisible();
  });

  it('explains rate admission refusals', () => {
    expect(previewRefusal(409, { code: 'rate_not_approved' })).toMatchObject({
      reload: true,
      text: expect.stringContaining('input basis'),
    });
    expect(previewRefusal(409, { code: 'rate_unit_incompatible' }).text).toContain(
      'reviewed relationship'
    );
  });
});
