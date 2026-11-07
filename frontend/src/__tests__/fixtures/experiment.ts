import type { ExperimentDetail } from '@/lib/validation/experiments.schema';

export function experimentFixture(overrides: Partial<ExperimentDetail> = {}): ExperimentDetail {
  return {
    id: 'ffffffff-1111-4222-8333-444444444444',
    name: 'Study',
    objective: null,
    description: null,
    program: null,
    experiment_type: 'unknown',
    owner_membership_id: null,
    predecessor_id: null,
    owner: null,
    predecessor: null,
    status: 'planned',
    editable: true,
    legacy_status: null,
    record_revision: '1',
    context_revision: '1',
    run_count: 0,
    planned_unit_count: 0,
    bound_unit_count: 0,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,
    created_at: '2026-09-05T00:00:00Z',
    updated_at: '2026-09-05T00:00:00Z',
    ...overrides,
  };
}
