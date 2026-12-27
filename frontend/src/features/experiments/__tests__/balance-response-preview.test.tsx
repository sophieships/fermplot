import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { components } from '@/lib/api/generated/openapi';
import { BalancePreviewFacts } from '../components/balance-preview-facts';
import { ExperimentResponses } from '../components/experiment-responses';
import { balanceOptions, glucose, storedBalance } from './balance-response-fixtures';
import { balanceResult, experiment, ids } from './study-results-fixtures';

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const responses = `/api/experiments/${experiment.id}/responses`;
const runs = `/api/experiments/${experiment.id}/response-input-runs`;
const previewButton = () => screen.getByRole('button', { name: 'Preview on this run' });
const resultPanel = () => screen.findByRole('region', { name: 'Preview result' });
const roleField = (name: string) => within(screen.getByRole('group', { name }));
type Result = components['schemas']['BalanceResponsePreview']['result'];

function valueResult(overrides: Partial<Result> = {}): Result {
  return balanceResult({
    method: 'net_formation:v1',
    unit: 'g',
    basis: null,
    value: 12.5,
    actual_start_hours: 1.5,
    actual_end_hours: 12,
    ...overrides,
  });
}

async function openEditor(result: Result) {
  const post = vi.fn<(body: unknown) => void>();
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const { pathname } = new URL(input);
    if (pathname === '/api/balance-methods') return jsonResponse(balanceOptions);
    if (pathname === '/api/units') return jsonResponse([]);
    if (pathname === '/api/metric-types/selected')
      return jsonResponse({ catalogue_epoch: '1', metrics: [glucose] });
    if (pathname === responses)
      return jsonResponse(
        { responses: [storedBalance], total: 1, limit: 20, offset: 0 },
        { headers: { etag: `"experiment:${experiment.id}:7"` } }
      );
    if (pathname === runs)
      return jsonResponse({
        runs: [{ id: ids.run, name: 'Fermenter A', status: 'completed', membership: 'home' }],
        total: 1,
        offset: 0,
        limit: 50,
      });
    if (pathname === `${responses}/preview` && init?.method === 'POST') {
      post(JSON.parse(String(init.body)));
      return jsonResponse({
        kind: 'balance_response_preview',
        committed: false,
        snapshot: { run_id: ids.run },
        sources: [],
        result,
      });
    }
    throw new Error(`Unexpected request to ${pathname}`);
  });
  const user = userEvent.setup();
  await renderAt('/', <ExperimentResponses experiment={experiment} active />, {
    wrapper: testQueryWrapper(),
  });
  const edit = await screen.findByRole('button', { name: 'Edit response Glucose formed' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  const preview = within(screen.getByRole('region', { name: 'Preview on a run' }));
  const run = await preview.findByRole('option', { name: /Fermenter A/ });
  await user.selectOptions(preview.getByLabelText('Run'), run);
  return { user, post, preview };
}

afterEach(() => vi.unstubAllGlobals());

it('shows the observation times beside reported IVCD', () => {
  render(
    <BalancePreviewFacts
      result={valueResult({
        method: 'viable_cell_integrals:v1',
        actual_start_hours: 24,
        actual_end_hours: 72,
        viable_cell_integrals: {
          ivcc_cell_days: 4.25e9,
          ivcd_cell_days_per_l: 4e9,
          reported: {
            time_hours: 84,
            value_cell_days_per_l: 4e9,
            reading_times_hours: [12, 36, 60, 84],
          },
        },
      })}
      display={null}
      roleLabel={(role) => role}
      unit="cells·day"
    />
  );
  const reported = screen.getByText('Reported IVCD').nextElementSibling;
  expect(reported).toHaveTextContent('4.0e9 cells·day/L');
  expect(reported).toHaveTextContent('Readings at 12 h, 36 h, 60 h, 84 h');
});

it('posts the balance draft and shows its value, method unit, span and repeat disagreements', async () => {
  const { user, post } = await openEditor(
    valueResult({
      withdrawal_source: 'not_supplied',
      repeat_disagreements: {
        concentration: [
          {
            time_hours: 2,
            level: 'samples',
            readings: [],
            relative_spread: 0.2,
            threshold: 0.1,
            withheld: false,
          },
        ],
      },
    })
  );
  await user.click(previewButton());
  const panel = await resultPanel();
  expect(panel).toHaveTextContent('12.5 g');
  expect(panel).toHaveTextContent(
    'Analytical samples excluded because draw records are incomplete'
  );
  expect(panel).toHaveTextContent('1.5 h to 12 h');
  expect(panel).toHaveTextContent('Concentration1 repeat disagreement');
  expect(post).toHaveBeenCalledWith({
    run_id: ids.run,
    spec: {
      schema_version: 2,
      inputs: {
        concentration: {
          metric_id: ids.metric,
          source_kind: 'assay_results',
          acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
          assay_method: null,
        },
      },
      selection: {
        window: { kind: 'all' },
        quality: ['good'],
        missing_policy: 'no_result_with_reason',
      },
      calculation: { method: 'net_formation:v1', parameters: { max_bracket_gap_hours: 2 } },
    },
  });
});

it('shows a missing outcome and its reason under the concentration field', async () => {
  const { user } = await openEditor(
    valueResult({
      outcome: 'missing',
      value: null,
      reason: 'repeats_disagree',
      role: 'concentration',
      actual_start_hours: null,
      actual_end_hours: null,
    })
  );
  await user.click(previewButton());
  expect(await roleField('Concentration').findByRole('status')).toHaveTextContent(
    'Concentration — No value · The repeated readings disagree'
  );
});

it.each([null, 'not_propagated_through_balance'] as const)(
  'respects a growth fit’s uncertainty evidence when interval_withheld is %s',
  async (interval_withheld) => {
    const { user } = await openEditor(
      valueResult({
        method: 'growth_rate_on_amounts:v1',
        unit: '1/h',
        value: 0.16,
        fit: {
          n: 5,
          r_squared: 0.92,
          r_squared_reason: null,
          actual_start_hours: 1.5,
          actual_end_hours: 12,
          standard_error: 0.027,
          degrees_of_freedom: 3,
          residual_autocorrelation: 0.15,
          standard_error_reason: null,
        },
        interval_withheld,
      })
    );
    await user.selectOptions(screen.getByLabelText('Calculation'), 'Growth rate on amounts');
    await user.click(previewButton());
    const panel = await resultPanel();
    expect(panel).toHaveTextContent('0.16 1/h');
    if (interval_withheld === null) expect(panel).toHaveTextContent('Fit standard error0.027 1/h');
    else expect(panel).not.toHaveTextContent('Fit standard error');
  }
);

it('shows a local spec error and sends no preview request', async () => {
  const { user, post, preview } = await openEditor(valueResult());
  await user.clear(screen.getByLabelText('Maximum bracket gap (hours)'));
  expect(preview.getByRole('alert')).toHaveTextContent(
    'Maximum bracket gap: enter a finite number of hours.'
  );
  expect(previewButton()).toBeDisabled();
  await user.click(previewButton());
  expect(post).not.toHaveBeenCalled();
});

it('shows an invalid role outcome under Delivered', async () => {
  const { user } = await openEditor(
    valueResult({
      outcome: 'incompatible',
      value: null,
      reason: 'balance_role_invalid',
      role: 'delivered',
      actual_start_hours: null,
      actual_end_hours: null,
    })
  );
  await user.click(previewButton());
  expect(await roleField('Delivered').findByRole('status')).toHaveTextContent(
    'Delivered — Incompatible · The input does not meet the requirements for this role'
  );
});

it('clears the preview when the balance specification changes', async () => {
  const { user } = await openEditor(valueResult());
  await user.click(previewButton());
  await resultPanel();
  await user.click(screen.getByLabelText('Include suspect observations'));
  expect(screen.queryByRole('region', { name: 'Preview result' })).not.toBeInTheDocument();
});

it('refuses to render a value outcome without a point value', async () => {
  const { user, preview } = await openEditor(valueResult({ value: null }));
  await user.click(previewButton());
  expect(await preview.findByRole('alert')).toHaveTextContent('The preview returned no result.');
  expect(screen.queryByRole('region', { name: 'Preview result' })).not.toBeInTheDocument();
});
