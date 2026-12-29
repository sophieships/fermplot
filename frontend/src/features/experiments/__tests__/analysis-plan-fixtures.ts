import { type RecordedRequest, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
import type {
  AnalysisPlanRead,
  AnalysisPlanRevision,
} from '@/lib/api/endpoints/experiment-analysis-plan';
import type { PlannedUnitPage } from '@/lib/api/endpoints/experiment-design';
import type { components } from '@/lib/api/generated/openapi';
import { serveCapabilities, studyEtag, versioned } from './api-fixtures';
import { snapshot } from './experiment-design-fixtures';

export const experiment = experimentFixture();
const PLAN = '/api/experiments/{experiment_id}/analysis-plan';
const etag = studyEtag('4');
const createdAt = '2026-09-12T18:00:00Z';
export const initial: AnalysisPlanRevision = {
  id: 'eeeeeeee-1111-4222-8333-444444444444',
  revision: 1,
  document: { schema_version: 1 },
  control: { status: 'none', factors: [] },
  document_digest: 'a'.repeat(64),
  convention_version: 2,
  cause: 'first_use',
  first_use_operation: 'experiment.factors.edit',
  after_results: false,
  results_evidence: {},
  effects_captures: {},
  correction: false,
  correction_evidence: null,
  reason: null,
  changed_fields: [],
  actor: 'Alex',
  actor_principal_id: null,
  created_at: createdAt,
};
export const plan: AnalysisPlanRead = {
  current: initial,
  current_convention_version: 2,
  missing_declarations: ['primary_question'],
  effects_model_suggestion: { model: 'main_effects', reason: 'screening_design' },
  effects_factor_coding_suggestions: [],
  model_factors: snapshot.data.factors,
  equivalence_factors: [],
  response_options: [],
  revisions: [initial],
  total: 1,
  limit: 20,
  offset: 0,
};

export function respond(page: AnalysisPlanRead, tag = etag) {
  return jsonResponse(page, { headers: { ETag: tag } });
}

export function revisionReceipt() {
  return jsonResponse({
    receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
    idempotency_key: 'ui-test',
    operation: 'experiment.analysis_plan.revise',
    status_code: 200,
    committed_at: createdAt,
    result: {
      kind: 'experiment',
      id: experiment.id,
      record_revision: '5',
      context_revision: '5',
    },
  } satisfies components['schemas']['CommandReceiptRead']);
}

/** Serves the study's design. `canPlan: false` withholds design writes. */
export function setupRequests({
  read = () => respond(plan),
  write = revisionReceipt,
  units = [],
  canPlan = true,
}: {
  read?: (request: RecordedRequest) => Response | Promise<Response>;
  write?: () => Response;
  units?: PlannedUnitPage['units'];
  canPlan?: boolean;
} = {}) {
  const api = stubApiFetch();
  serveCapabilities(api, (operation) => operation !== 'experiments.design.write' || canPlan);
  api.on('get', PLAN, read);
  api.on('put', PLAN, write);
  api.on('get', '/api/experiments/{experiment_id}/factors', () => versioned(snapshot.data));
  api.on('get', '/api/experiments/{experiment_id}/design-units', () =>
    versioned({ units, total: units.length, limit: 20, offset: 0 })
  );
  api.on('get', '/api/units', []);
  return {
    api,
    writes: () => api.requestsTo('put', PLAN),
    reads: () => api.requestsTo('get', PLAN).map(({ query }) => query),
  };
}
