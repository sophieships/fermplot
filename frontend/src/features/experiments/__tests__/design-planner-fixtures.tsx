import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import type { DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { ExperimentDesign } from '../components/experiment-design';
import { experiment, plan, respond } from './analysis-plan-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

export const session = vi.fn(() => ({ scopeKey: 'viewer', role: 'viewer' }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => {
    const { scopeKey, role } = session();
    return { scopeKey, principal: { active_workspace: { role } } };
  },
}));
export const canRead = vi.fn((operation: string) => operation === 'experiments.read');
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: canRead,
    retains: canRead,
    writeUnavailableReason: 'Writes unavailable.',
  }),
}));
afterEach(() => {
  canRead.mockReset();
  session.mockReset();
  vi.unstubAllGlobals();
});

export function scientist() {
  session.mockReturnValue({ scopeKey: 'scientist', role: 'scientist' });
  canRead.mockImplementation((operation) =>
    ['experiments.read', 'experiments.design.write'].includes(operation)
  );
}

export const pressure = 'aaaaaaaa-1111-4222-8333-444444444444';
export const unit = 'bbbbbbbb-1111-4222-8333-444444444444';
export const factors = [
  factor,
  {
    ...factor,
    id: pressure,
    position: 2,
    name: 'Pressure',
    active_version: {
      ...factor.active_version,
      id: pressure,
      name: 'Pressure',
      unit_id: unit,
      dimensionless: false,
    },
  },
];
export const proposal: DesignProposalPreview['proposals'][number] = {
  key: 'targeted',
  algorithm_version: 4,
  shared_settings: 0,
  alternative_phase: null,
  alternative_label: null,
  warnings: [],
  runs: [
    {
      standard_order: 2,
      settings: { [id]: '2', [pressure]: '100000000.000000000000000002' },
      center: false,
    },
    { standard_order: 1, settings: { [id]: '1', [pressure]: '100000000' }, center: false },
  ],
  metrics: {
    rank: 3,
    columns: 3,
    residual_df: 5,
    estimable: true,
    power: 0.92,
    standard_error: 1.23,
    worst_loss_estimable: true,
    worst_loss_full_rank: false,
    worst_loss_power: null,
    center_prediction_se: 0.5,
    mean_prediction_se: 0.7,
    median_prediction_se: 0.8,
    p90_prediction_se: 0.9,
    worst_prediction_se: 1.2,
    confounded_terms: [],
    max_vif: 1,
    max_alias_shift: 0,
    exact_alias_count: 0,
    strongest_alias: null,
  },
  efficiency: {
    pool: 'corners',
    pool_size: 6,
    fixed_count: 0,
    added_count: 8,
    c_efficiency_lower_bound: 0.99999,
    d_efficiency_lower_bound: 0.8125,
    i_efficiency_lower_bound: 0.5,
  },
};

type Mixed = NonNullable<DesignProposalPreview['proposals'][number]['mixed']>;
export function mixedPreview(metrics: Mixed | null, second?: Mixed, scale: 'raw' | 'log' = 'raw') {
  return jsonResponse(
    {
      proposals: metrics
        ? [
            {
              ...proposal,
              key: 'crossed_factorial',
              metrics: null,
              efficiency: null,
              mixed: metrics,
              runs: [
                { standard_order: 2, center: true, settings: { [id]: '01', [pressure]: '3' } },
                { standard_order: 1, center: false, settings: { [id]: '1', [pressure]: '2' } },
              ],
            },
            ...(second
              ? [
                  {
                    ...proposal,
                    key: 'crossed_face_centered_ccd',
                    metrics: null,
                    efficiency: null,
                    mixed: second,
                    runs: [
                      { standard_order: 1, center: false, settings: second.losses[0].settings },
                    ],
                  },
                ]
              : []),
          ]
        : [],
      digest: 'd'.repeat(64),
      existing_count: 0,
      contributing_count: 0,
      pending_unit_ids: [],
      missing_unit_ids: [],
      missing_settings: [],
      response_scale: scale,
      prediction_block: null,
      baseline: null,
      remaining_capacity: 0,
      warnings: metrics ? [] : ['No complete crossed layout fits. Increase the non-center count.'],
    } satisfies DesignProposalPreview,
    { headers: { ETag: snapshot.etag } }
  );
}

export function design(row = experiment) {
  return <ExperimentDesign experiment={row} active onAssignRuns={vi.fn()} />;
}

export function homePage(row = experiment, total = row.run_count) {
  const { id: experiment_id, record_revision, context_revision } = row;
  return { study: { experiment_id, record_revision, context_revision }, total };
}

export async function renderPlanner(
  route: 'preview' | 'sizing',
  preview: () => Response | Promise<Response>,
  axes: Factor[] = factors,
  {
    study = experiment,
    analysis = plan,
    planned = [],
    archivedRuns = 0,
    unavailable,
    apply,
    history,
  }: {
    study?: typeof experiment;
    analysis?: typeof plan;
    planned?: PlannedUnit[];
    archivedRuns?: number;
    unavailable?: RegExp;
    apply?: () => Response | Promise<Response>;
    history?: (url: URL) => Response;
  } = {}
) {
  const requests: RequestInit[] = [];
  const writes: RequestInit[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(async (input, init) => {
      const path = new URL(String(input)).pathname;
      if (path.endsWith('/analysis-plan')) return respond(analysis, snapshot.etag);
      if (path.endsWith('/response-input-runs')) {
        const params = new URL(String(input)).searchParams;
        return jsonResponse(
          homePage(
            study,
            study.run_count + (params.get('include_archived') === 'true' ? archivedRuns : 0)
          )
        );
      }
      if (path.endsWith('/design-units'))
        return jsonResponse(
          { units: planned, total: planned.length, limit: 200, offset: 0 },
          { headers: { ETag: snapshot.etag } }
        );
      if (path.endsWith('/factors'))
        return jsonResponse(
          { ...snapshot.data, factors: axes, total: axes.length },
          { headers: { ETag: snapshot.etag } }
        );
      if (path === '/api/units') return jsonResponse([{ id: unit, symbol: 'kPa' }]);
      if (path === `/api/experiments/${id}/design-proposals/${route}` && init?.method === 'POST') {
        requests.push(init);
        return preview();
      }
      if (path === `/api/experiments/${id}/design-proposals/apply` && init?.method === 'POST') {
        writes.push(init);
        if (apply) return apply();
      }
      if (path === `/api/experiments/${id}/design-proposals/history` && init?.method === 'GET') {
        return history
          ? history(new URL(String(input)))
          : jsonResponse({ designs: [], total: 0, limit: 5, offset: 0 });
      }
      throw new Error(`Unexpected request to ${path}`);
    })
  );
  const client = createTestQueryClient();
  const view = await renderAt('/', design(study), { wrapper: testQueryWrapper(client) });
  const user = userEvent.setup();
  await user.click(await screen.findByRole('tab', { name: 'Planner' }));
  if (unavailable) await screen.findByText(unavailable);
  else await screen.findByRole('region', { name: 'Run planner' });
  return { requests, writes, client, user, ...view };
}

export function cells(row: HTMLElement) {
  return within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent);
}

export function field(name: RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}

export function receipt() {
  return jsonResponse({
    receipt_id: unit,
    operation: 'experiment.design.apply',
    idempotency_key: 'saved',
    status_code: 200,
    committed_at: '2026-11-08T16:00:00Z',
    result: { kind: 'experiment', id, record_revision: '2', context_revision: '2' },
  } satisfies ExperimentReceipt);
}
