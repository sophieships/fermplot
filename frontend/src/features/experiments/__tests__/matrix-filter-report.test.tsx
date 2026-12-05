import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { MatrixFilterReport } from '../components/matrix-filter-report';
import { MatrixPageControls } from '../components/results-matrix';
import { emptyMatrixSelection } from '../hooks/use-study-results';
import { ids, study } from './study-results-fixtures';

it.each([
  [0, 0, 0, 'No runs selected.'],
  [24, 0, 24, 'No runs could be evaluated for this table filter.'],
  [24, 24, 0, 'No runs match this table filter.'],
] as const)(
  'explains a filtered empty page with %i candidates and %i evaluated',
  async (runs, evaluated, excluded, message) => {
    const exclusions = Array.from({ length: excluded }, (_, index) => ({
      run_id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
      run_name: `B${String(index + 1).padStart(2, '0')}`,
      reason: {
        kind: 'response' as const,
        freshness: 'stale' as const,
        freshness_reasons: ['run_changed' as const],
        unavailable_reason: null,
        outcome_reason: null,
        failure_code: index === 20 ? ('storage_refused' as const) : null,
      },
    }));
    const projection = study({
      selection: {
        ...study().selection,
        value_filter: { kind: 'response', response_id: ids.response, operator: 'lt', value: '70' },
      },
      rows: [],
      resolved_run_ids: [],
      filtered_runs: 0,
      filter_coverage: { evaluated_runs: evaluated, not_evaluable_runs: excluded, exclusions },
      totals: { ...study().totals, runs, home_runs: runs, references: 0 },
    });
    const user = userEvent.setup();
    const onHistory = vi.fn();
    await renderAt(
      '/',
      <>
        <MatrixFilterReport study={projection} onHistory={onHistory} />
        <MatrixPageControls
          study={projection}
          selection={emptyMatrixSelection(50)}
          disabled={false}
          onChange={() => {}}
        />
      </>
    );

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(
      screen.getByText(`0 matched · ${evaluated} evaluated · ${excluded} not evaluable`)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    if (excluded) {
      await user.click(screen.getByText('Runs not evaluable'));
      const list = screen.getByRole('list', { name: 'Runs not evaluable' });
      expect(within(list).getAllByRole('listitem')).toHaveLength(24);
      const link = within(list).getByRole('link', { name: 'B21' });
      expect(link).toHaveAttribute('href', '/runs/00000000-0000-4000-8000-000000000021');
      expect(link.closest('li')).toHaveTextContent('Stale: the run data changed');
      expect(link.closest('li')).toHaveTextContent(
        'Latest job failed: This workspace has no storage allowance left for results.'
      );
      await user.click(within(list).getByRole('button', { name: 'History and changes for B21' }));
      expect(onHistory).toHaveBeenCalledWith(
        expect.objectContaining({
          runId: '00000000-0000-4000-8000-000000000021',
          responseId: ids.response,
        })
      );
    }
  }
);

it.each([
  [false, 'Missing planned value for Dose'],
  [true, `Missing planned value for Dose · ${ids.factorVersion}`],
] as const)(
  'labels a missing factor when a second version is displayed (%s)',
  async (multiple, reason) => {
    const column = {
      factor_id: ids.factor,
      factor_version_id: ids.factorVersion,
      factor_name: 'Dose',
      kind: 'numeric' as const,
      unit_id: null,
      dimensionless: true,
    };
    const projection = study({
      selection: {
        ...study().selection,
        condition_kind: 'planned',
        value_filter: {
          kind: 'factor',
          factor_version_id: ids.factorVersion,
          operator: 'gt',
          value: '1',
        },
      },
      factor_columns: multiple
        ? [column, { ...column, factor_version_id: ids.specVersion }]
        : [column],
      filtered_runs: 1,
      filter_coverage: {
        evaluated_runs: 2,
        not_evaluable_runs: 1,
        exclusions: [
          {
            run_id: ids.secondRun,
            run_name: 'Missing dose',
            reason: { kind: 'factor', factor_version_id: ids.factorVersion },
          },
        ],
      },
    });
    const user = userEvent.setup();
    await renderAt('/', <MatrixFilterReport study={projection} onHistory={vi.fn()} />);
    await user.click(screen.getByText('Runs not evaluable'));

    const list = screen.getByRole('list', { name: 'Runs not evaluable' });
    expect(within(list).getByText(reason, { exact: true })).toBeInTheDocument();
  }
);
