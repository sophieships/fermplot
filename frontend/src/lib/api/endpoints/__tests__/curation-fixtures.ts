import type { CurationAction, CurationMutationResponse } from '../curation';

export function curationActionFixture(
  runId: string,
  overrides: Partial<CurationAction> = {}
): CurationAction {
  return {
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    action_type: 'mark_suspect',
    status: 'applied',
    replay_outcomes: [],
    actor: 'curator',
    reason: 'Review point',
    note: null,
    affected_count: 1,
    target_identity: null,
    selection_query: null,
    before_state: { measurements: [] },
    after_state: { measurements: [] },
    audit_target_metadata: { run_ids: [runId] },
    reversed_action_id: null,
    reversed_by_action_id: null,
    created_at: '2026-05-10T00:00:00Z',
    updated_at: '2026-05-10T00:00:00Z',
    ...overrides,
  };
}

export function curationMutationFixture(
  runId: string,
  overrides: Partial<CurationMutationResponse> = {}
): CurationMutationResponse {
  return {
    ...curationActionFixture(runId),
    run_data_revisions: [{ run_id: runId, data_revision: '7' }],
    ...overrides,
  };
}
