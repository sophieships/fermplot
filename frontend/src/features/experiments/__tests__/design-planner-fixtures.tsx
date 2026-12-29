import type { QueryClient } from '@tanstack/react-query';
import { act, fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, vi } from 'vitest';
import {
  answer,
  type RecordedRequest,
  type Reply,
  stubApiFetch,
  typedResponse,
} from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { DesignProposalPreview, SizingRead } from '@/lib/api/endpoints/design-planner';
import type { Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import type { components } from '@/lib/api/generated/openapi';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
import { ExperimentDesign } from '../components/experiment-design';
import { experiment, plan, respond } from './analysis-plan-fixtures';
import { serveCapabilities, settle, versioned } from './api-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

/** The signed-in user and the operations their workspace serves, which a test may change. */
export const session: { user: TestUser; can: (operation: SessionOperation) => boolean } = {
  user: {},
  can: () => false,
};
const READS: SessionOperation[] = ['experiments.read'];
beforeEach(() => {
  session.user = { scopeKey: 'viewer', role: 'viewer' };
  session.can = (operation) => READS.includes(operation);
});

export function scientist() {
  session.user = { scopeKey: 'scientist', role: 'scientist' };
  session.can = (operation) => [...READS, 'experiments.design.write'].includes(operation);
}

/** Serves `can` from now on and has the open page read it. */
export function changeCapabilities(client: QueryClient, can: typeof session.can) {
  session.can = can;
  return act(() => client.invalidateQueries({ queryKey: ['session-capabilities'] }));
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
  return typedResponse(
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
  return {
    study: { experiment_id, record_revision, context_revision },
    runs: [],
    total,
    limit: 1,
    offset: 0,
    selection_mode: 'page' as const,
  };
}

interface PlannerOptions {
  study?: typeof experiment;
  analysis?: typeof plan;
  planned?: PlannedUnit[];
  archivedRuns?: number;
  unavailable?: RegExp;
  apply?: Reply<ExperimentReceipt>;
  history?: Reply<components['schemas']['PlannerHistory']>;
}
// A union of calls, so that each route takes only its own reply.
type PlannerCall =
  | [
      route: 'preview',
      reply: Reply<DesignProposalPreview>,
      axes?: Factor[],
      options?: PlannerOptions,
    ]
  | [route: 'sizing', reply: Reply<SizingRead>, axes?: Factor[], options?: PlannerOptions];

export async function renderPlanner(
  ...[route, preview, axes = factors, options = {}]: PlannerCall
) {
  const {
    study = experiment,
    analysis = plan,
    planned = [],
    archivedRuns = 0,
    unavailable,
    apply,
    history,
  } = options;
  const requests: RecordedRequest[] = [];
  const writes: RecordedRequest[] = [];
  const api = stubApiFetch();
  serveCapabilities(api, (operation) => session.can(operation));
  api.on('get', '/api/experiments/{experiment_id}/analysis-plan', () =>
    respond(analysis, snapshot.etag)
  );
  api.on('get', '/api/experiments/{experiment_id}/response-input-runs', ({ query }) =>
    homePage(study, study.run_count + (query.get('include_archived') === 'true' ? archivedRuns : 0))
  );
  api.on('get', '/api/experiments/{experiment_id}/design-units', () =>
    versioned({ units: planned, total: planned.length, limit: 200, offset: 0 })
  );
  api.on('get', '/api/experiments/{experiment_id}/factors', () =>
    versioned({ ...snapshot.data, factors: axes, total: axes.length })
  );
  api.on('get', '/api/units', () => [
    unitFixture({
      id: unit,
      name: 'kilopascal',
      symbol: 'kPa',
      unit_type: 'pressure',
      base_unit_id: null,
    }),
  ]);
  api.on('post', `/api/experiments/{experiment_id}/design-proposals/${route}`, (request) => {
    requests.push(request);
    return answer(preview, request);
  });
  if (apply)
    api.on('post', '/api/experiments/{experiment_id}/design-proposals/apply', (request) => {
      writes.push(request);
      return answer(apply, request);
    });
  api.on(
    'get',
    '/api/experiments/{experiment_id}/design-proposals/history',
    history ?? { designs: [], total: 0, limit: 5, offset: 0 }
  );
  const view = await renderApp(design(study), { auth: () => session.user });
  const client = view.queryClient;
  await settle(client);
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
  return {
    receipt_id: unit,
    operation: 'experiment.design.apply',
    idempotency_key: 'saved',
    status_code: 200,
    committed_at: '2026-11-08T16:00:00Z',
    result: { kind: 'experiment', id, record_revision: '2', context_revision: '2' },
  } satisfies ExperimentReceipt;
}
