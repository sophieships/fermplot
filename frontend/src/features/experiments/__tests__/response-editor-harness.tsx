import userEvent from '@testing-library/user-event';
import { answer, inTurn, type Reply, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  analysisChoices,
  listedMetricFixture,
  responseSaveReceipt,
  type selectedMetricFixture,
} from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { renderApp } from '@/__tests__/test-app';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { BalanceMethodsRead } from '@/lib/api/endpoints/balance-methods';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { Species } from '@/lib/api/endpoints/species';
import type { components } from '@/lib/api/generated/openapi';
import { ExperimentResponses } from '../components/experiment-responses';
import { serveCapabilities, settle, versioned } from './api-fixtures';
import { balanceOptions } from './balance-response-fixtures';
import { ids, experiment as study } from './study-results-fixtures';

interface ServedResponses {
  experiment?: ExperimentDetail;
  responses?: ResponseDefinition[];
  methods?: BalanceMethodsRead;
  metrics?: ReturnType<typeof selectedMetricFixture>[];
  species?: Pick<Species, 'code' | 'name' | 'formula'>[];
  cohortHasGasSources?: boolean;
  /** The answer to the first save. Later saves succeed. */
  refusal?: Response;
  /** The `result` of a balance preview, which a test may cut down to what the page prints. */
  previewed?: unknown;
}

function speciesRead(fields: Pick<Species, 'code' | 'name' | 'formula'>): Species {
  return {
    alternative_names: [],
    ash_fraction: null,
    carbon_fraction: null,
    charge: 0,
    citation: null,
    created_at: '2026-06-01T00:00:00Z',
    degree_of_reduction: null,
    formula_kind: fields.formula === null ? null : 'molecular',
    fraction_source: null,
    gives: [],
    inchikey: null,
    molar_mass: null,
    nitrogen_fraction: null,
    pubchem_cid: null,
    updated_at: '2026-06-01T00:00:00Z',
    used_by_cells: 'not_known',
    version: 1,
    ...fields,
  };
}

export type User = ReturnType<typeof userEvent.setup>;

/** Opens the Responses section on a study whose catalogue offers `metrics` and `methods`. */
export async function openResponses({
  experiment = study,
  responses = [],
  methods = balanceOptions,
  metrics = [],
  species = [],
  cohortHasGasSources = false,
  refusal,
  previewed,
}: ServedResponses = {}) {
  const api = stubApiFetch();
  let revision = '1';
  serveCapabilities(api);
  api.on('get', '/api/balance-methods', methods);
  api.on('get', '/api/analysis-choices', () => analysisChoices);
  api.on('get', '/api/event-kinds', []);
  api.on('get', '/api/units', [
    unitFixture({
      id: ids.unit,
      symbol: 'g/L',
      name: 'grams per liter',
      unit_type: 'concentration',
      base_unit_id: null,
    }),
  ]);
  api.on('get', '/api/species', ({ query }) => {
    const rows = species.filter(({ code }) => code === query.get('name')).map(speciesRead);
    return { species: rows, total: rows.length, limit: 50, offset: 0 };
  });
  api.on('get', '/api/metric-types/selected', ({ query }) => ({
    catalogue_epoch: '1',
    metrics: metrics.filter(({ id }) => query.getAll('ids').includes(id)),
  }));
  api.on('get', '/api/metrics', ({ query }) => {
    const rows = metrics.filter(
      (metric) =>
        metric.quantity_kind === query.get('quantity_kind') &&
        (!query.has('species') || metric.species === query.get('species'))
    );
    return { metrics: rows.map(listedMetricFixture), total: rows.length, limit: 50, offset: 0 };
  });
  api.on('get', '/api/experiments/{experiment_id}', () => ({
    ...experiment,
    record_revision: revision,
  }));
  api.on('get', '/api/experiments/{experiment_id}/responses', () =>
    versioned(
      {
        responses,
        cohort_has_gas_sources: cohortHasGasSources,
        total: responses.length,
        limit: 20,
        offset: 0,
      },
      revision
    )
  );
  const reply: Reply<components['schemas']['CommandReceiptRead']> = refusal
    ? inTurn(refusal, responseSaveReceipt)
    : responseSaveReceipt;
  api.on('put', '/api/experiments/{experiment_id}/responses', (request) => {
    revision = '2';
    return answer(reply, request);
  });
  api.on('get', '/api/experiments/{experiment_id}/response-input-runs', () => ({
    study: {
      experiment_id: experiment.id,
      record_revision: revision,
      context_revision: experiment.context_revision,
    },
    selection_mode: 'page' as const,
    runs: [
      {
        id: ids.run,
        name: 'Fermenter A',
        status: 'completed' as const,
        membership: 'home' as const,
        data_revision: '1',
        reference_id: null,
        reference_label: null,
      },
    ],
    total: 1,
    offset: 0,
    limit: 50,
  }));
  api.on('post', '/api/experiments/{experiment_id}/responses/preview', () =>
    jsonResponse({
      kind: 'balance_response_preview',
      committed: false,
      snapshot: { run_id: ids.run },
      sources: [],
      result: previewed,
    })
  );
  const { queryClient } = await renderApp(<ExperimentResponses experiment={experiment} active />, {
    auth: { role: 'scientist' },
  });
  await settle(queryClient);
  return {
    api,
    user: userEvent.setup(),
    /** Every batch sent, as its body and its If-Match tag. */
    saves: () =>
      api
        .requestsTo('put', '/api/experiments/{experiment_id}/responses')
        .map(({ body, headers }) => [body, headers.get('If-Match')]),
    previews: () =>
      api
        .requestsTo('post', '/api/experiments/{experiment_id}/responses/preview')
        .map(({ body }) => body),
  };
}
