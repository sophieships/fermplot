import { fireEvent, screen } from '@testing-library/react';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import { ingestionJob, ingestionResult } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import type { components } from '@/lib/api/generated/openapi';
import type { DestinationAccess } from '../components/file-upload';

export const UNITS = '/api/experiments/{experiment_id}/design-units';
export const experimentId = 'ffffffff-1111-4222-8333-444444444444';
export const unitId = 'eeeeeeee-1111-4222-8333-444444444444';
export const boundUnitId = 'dddddddd-1111-4222-8333-444444444444';
const jobId = 'cccccccc-1111-4222-8333-444444444444';
export const runId = 'bbbbbbbb-1111-4222-8333-444444444444';

export function experiment(overrides: Partial<ExperimentDetail> = {}): ExperimentDetail {
  return {
    id: experimentId,
    name: 'Glucose feed screen',
    description: null,
    status: 'planned',
    editable: true,
    run_count: 0,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-02T00:00:00Z',
    objective: 'Find the feed rate',
    experiment_type: 'optimization',
    program: null,
    owner_membership_id: null,
    predecessor_id: null,
    record_revision: '3',
    context_revision: '3',
    planned_unit_count: 2,
    bound_unit_count: 1,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,
    owner: null,
    predecessor: null,
    ...overrides,
  };
}

export function unit(id: string, overrides: Partial<PlannedUnit> = {}): PlannedUnit {
  return {
    id,
    current_run_id: null,
    label: id === unitId ? 'Reactor A' : 'Reactor B',
    position: id === unitId ? 1 : 2,
    sample_role: 'treatment',
    design_role: 'factorial',
    replicate_kind: 'independent',
    block_label: 'Block 1',
    replicate_group: null,
    placement: 'Bay 3',
    note: null,
    retired_at: null,
    ...overrides,
  };
}

export function receipt(revision = '3'): components['schemas']['UploadDestinationAccepted'] {
  return {
    receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
    result_kind: 'ingestion_job',
    job_id: jobId,
    destination: { experiment_id: experimentId, unit_id: unitId },
    expected_record_revision: revision,
    expected_context_revision: revision,
  };
}

export function job(
  status: IngestionJobDetail['status'],
  overrides: Partial<IngestionJobDetail> = {}
): IngestionJobDetail {
  return ingestionJob({
    id: jobId,
    data_source_id: '99999999-1111-4222-8333-444444444444',
    run_id: runId,
    filename: 'data.csv',
    status,
    actor: 'tester',
    current_step: status === 'pending' ? 'queued' : 'curate',
    result:
      status === 'completed'
        ? ingestionResult({
            run_id: runId,
            rows_processed: 3,
            columns_detected: ['Time (h)', 'OD 600'],
            resolution_status: {
              resolved: ['OD 600'],
              ambiguous: {},
              unresolved: [],
            },
            destination: {
              experiment_id: experimentId,
              unit_id: unitId,
              binding_id: '77777777-1111-4222-8333-444444444444',
              receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
              record_revision: '4',
              context_revision: '4',
            },
          })
        : null,
    created_at: '2026-09-05T12:00:00Z',
    updated_at: '2026-09-05T12:00:00Z',
    ...overrides,
  });
}

export const access: DestinationAccess = { retained: true, verified: true, reason: null };

/** Serves `current` and its `units` through the study endpoints the upload destination reads. */
export function serveStudy(api: ApiFetchStub, current: ExperimentDetail, units: PlannedUnit[]) {
  api.on('get', '/api/experiments', { experiments: [current], total: 1, limit: 20, offset: 0 });
  api.on('get', '/api/experiments/{experiment_id}', current);
  api.on('get', UNITS, ({ query }) => {
    const ids = query.getAll('unit_ids');
    const rows = ids.length > 0 ? units.filter((row) => ids.includes(row.id)) : units;
    return jsonResponse(
      { units: rows, total: rows.length, limit: 20, offset: 0 },
      { headers: { ETag: `"experiment:${current.id}:${current.record_revision}"` } }
    );
  });
}

export function pickBoundRun() {
  fireEvent.click(
    screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
  );
}

export async function chooseUnitDestination() {
  pickBoundRun();
  fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
  fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));
  await screen.findByTestId('upload-destination-review');
}
