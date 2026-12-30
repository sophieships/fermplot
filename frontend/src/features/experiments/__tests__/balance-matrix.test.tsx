import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { components } from '@/lib/api/generated/openapi';
import { balanceDisplay } from '@/lib/results-display';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { RetainedBalanceResultSchema } from '@/lib/validation/retained-response-result.schema';
import { MatrixTable } from '../components/results-matrix';
import { emptyMatrixSelection } from '../hooks/use-study-results';
import { balanceResult, cell, ids, run, study, withBalance } from './study-results-fixtures';

it.each(['not_supplied'] as const)(
  'marks omitted analytical samples for net formation with withdrawal source %s',
  (withdrawal_source) => {
    const snapshot = withBalance(study());
    const scalar = balanceResult({
      method: 'net_formation:v1',
      unit: 'g',
      basis: null,
      value: 0,
      withdrawal_source,
    });
    const formation = cell({
      response_id: snapshot.responses[1].id,
      method: scalar.method,
      evidence: null,
      scalar,
    });
    render(
      <MatrixTable
        study={{ ...snapshot, rows: [run({ cells: [cell(), formation] })] }}
        selection={emptyMatrixSelection(50)}
      />
    );
    const row = screen.getByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent('0 g');
    expect(within(row).queryByText(/Analytical samples excluded/) !== null).toBe(
      withdrawal_source === 'not_supplied'
    );
  }
);

it.each([
  [null, 'Sample share unavailable'],
  [0.125, 'Sample share 12.5 %'],
] as const)('displays a retained analytical sample share of %s', (share, text) => {
  const result = RetainedBalanceResultSchema.parse(
    balanceResult({
      method: 'volumetric_productivity:v1',
      unit: 'g/(L·h)',
      basis: null,
      withdrawal_source: share === null ? 'not_supplied' : 'samples',
      productivity: { sample_share: share, turnaround_label: 'excludes turnaround' },
    })
  );
  expect(balanceDisplay(result).detail).toBe(`${text} · excludes turnaround`);
});

it.each([[0, 0, 'Bounded at 0']])(
  'formats the balance range %s to %s as %s',
  (lower, upper, text) => {
    const display = balanceDisplay(
      balanceResult({
        outcome: 'bounded',
        value: null,
        reason: 'residual_below_quantification_limit',
        bounds: { lower, upper, assays: [] },
      })
    );
    expect(display.text).toBe(text);
  }
);

it('shows the refusal message of the server in place of the generic reason', () => {
  const display = balanceDisplay(
    balanceResult({
      outcome: 'incompatible',
      value: null,
      reason: 'gas_source_invalid',
      role: 'gas.outlet.oxygen',
      message: 'Expected one eligible acquisition.',
    })
  );
  expect(display.detail).toBe('Expected one eligible acquisition. · gas.outlet.oxygen');
});

it('reads point values, ranges and partial coverage alongside a frozen scalar result', () => {
  const balance = balanceResult();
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
    run({
      id: ids.referenceEntry,
      name: 'Run D',
      cells: [
        cell(),
        {
          ...balanceCell,
          scalar: balanceResult({
            outcome: 'ambiguous',
            value: null,
            reason: 'run_fact_acquisition_ambiguous',
            role: 'run.volume',
            time_hours: 5,
          }),
        },
      ],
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
  expect(screen.getByText('Multiple acquisitions for run.volume at 5 h')).toBeInTheDocument();
  expect(
    within(screen.getByRole('row', { name: /Run A/ })).getByText('13.5 frozen g/L')
  ).toBeInTheDocument();
});
