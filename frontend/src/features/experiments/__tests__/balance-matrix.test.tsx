import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { components } from '@/lib/api/generated/openapi';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { MatrixTable } from '../components/results-matrix';
import { emptyMatrixSelection } from '../hooks/use-study-results';
import { cell, ids, run, study, withBalance } from './study-results-fixtures';

it('reads point values, ranges and partial coverage alongside a frozen scalar result', () => {
  const balance: components['schemas']['RetainedBalanceResult'] = {
    schema_version: 2,
    run_id: ids.run,
    method: 'yield:v1',
    implementation_digest: 'a'.repeat(64),
    outcome: 'value',
    value: 0.5,
    reason: null,
    unit: '1',
    basis: 'g/g',
    bounds: null,
    display_value: null,
    volume_source: 'measured',
    withdrawal_source: 'samples',
    deliveries: {},
    delivered_g: {},
    ignored_delivered_species: [],
    pooled: {},
    repeat_advisories: {},
    sample_share_warnings: [],
    volume_warning: null,
    fit: null,
    interval_covers: null,
    interval_withheld: 'not_propagated_through_balance',
    coverage: null,
    missing_terms: [],
  };
  const snapshot = withBalance(study());
  const response = snapshot.responses[1];
  const balanceCell = cell({ response_id: response.id, method: 'yield:v1', evidence: null });
  const bounded: components['schemas']['RetainedBalanceResult'] = {
    ...balance,
    run_id: ids.secondRun,
    outcome: 'bounded',
    value: null,
    reason: 'residual_below_quantification_limit',
    bounds: {
      lower: 0.5,
      upper: 0.5051,
      assays: [{ assay_origin: 'closing', time_hours: 10, reporting_limit_g_per_l: 0.1 }],
    },
  };
  const partial: components['schemas']['RetainedBalanceResult'] = {
    ...balance,
    run_id: ids.reference,
    method: 'mass_closure:v1',
    outcome: 'missing',
    value: null,
    reason: 'partial_coverage',
    coverage: 'partial',
    missing_terms: ['liquid_outflow'],
  };
  const rows = [
    { ...run(), cells: [cell(), { ...balanceCell, scalar: balance }] },
    {
      ...run({ id: ids.secondRun, name: 'Run B' }),
      cells: [cell(), { ...balanceCell, scalar: bounded }],
    },
    run({
      id: ids.reference,
      name: 'Run C',
      cells: [cell(), { ...balanceCell, method: partial.method, scalar: partial }],
    }),
  ];
  const stored = { ...snapshot, rows };
  expect(PreparedStudySchema.safeParse(stored).success).toBe(true);
  expect(
    PreparedStudySchema.safeParse({
      ...stored,
      rows: [{ ...rows[1], cells: [{ ...balanceCell, scalar: { ...bounded, bounds: null } }] }],
    }).success
  ).toBe(false);
  render(<MatrixTable study={stored} selection={emptyMatrixSelection(50)} />);
  expect(screen.getByText('0.5 g/g')).toBeInTheDocument();
  expect(screen.getByText('0.5000 to 0.5051')).toBeInTheDocument();
  expect(screen.getByText('Missing terms: liquid_outflow')).toBeInTheDocument();
  expect(
    within(screen.getByRole('row', { name: /Run A/ })).getByText('13.5 frozen g/L')
  ).toBeInTheDocument();
});
