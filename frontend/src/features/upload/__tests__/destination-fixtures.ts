import { act, fireEvent, screen } from '@testing-library/react';
import type { Mock } from 'vitest';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import type { DestinationAccess } from '../components/file-upload';

interface StudyMocks {
  experimentGet: Mock;
  experimentList: Mock;
  units: Mock;
}

export const experimentId = 'ffffffff-1111-4222-8333-444444444444';
export const unitId = 'eeeeeeee-1111-4222-8333-444444444444';
export const boundUnitId = 'dddddddd-1111-4222-8333-444444444444';
export const jobId = 'cccccccc-1111-4222-8333-444444444444';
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
    legacy_status: null,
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

export function receipt(revision = '3') {
  return {
    receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
    result_kind: 'ingestion_job' as const,
    job_id: jobId,
    destination: { experiment_id: experimentId, unit_id: unitId },
    expected_record_revision: revision,
    expected_context_revision: revision,
  };
}

export function job(status: string, overrides: Record<string, unknown> = {}) {
  return {
    id: jobId,
    data_source_id: '99999999-1111-4222-8333-444444444444',
    run_id: runId,
    filename: 'data.csv',
    status,
    actor: 'tester',
    current_step: status === 'pending' ? 'queued' : 'curate',
    step_details: {},
    failure_kind: null,
    error_code: null,
    safe_error_message: null,
    retry_allowed: false,
    result:
      status === 'completed'
        ? {
            file_id: null,
            run_id: runId,
            data_revision: '1',
            filename: 'data.csv',
            rows_processed: 3,
            columns_detected: ['Time (h)', 'OD 600'],
            time_ranges: {},
            resolution_status: {
              resolved: ['OD 600'],
              auto_created: [],
              ambiguous: {},
              fallback: [],
              unresolved: [],
            },
            skipped_measurements: [],
            warnings: [],
            destination: {
              experiment_id: experimentId,
              unit_id: unitId,
              binding_id: '77777777-1111-4222-8333-444444444444',
              receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
              record_revision: '4',
              context_revision: '4',
            },
          }
        : null,
    job_attempt: 1,
    last_error_at: null,
    started_at: null,
    completed_at: null,
    created_at: '2026-09-05T12:00:00Z',
    updated_at: '2026-09-05T12:00:00Z',
    ...overrides,
  };
}

export const access: DestinationAccess = { retained: true, verified: true, reason: null };

/** Serves `current` and its `units` through the study endpoints the upload destination reads. */
export function studyServer(mocks: StudyMocks) {
  return (current: ExperimentDetail, units: PlannedUnit[]): void => {
    mocks.experimentGet.mockImplementation(async () => current);
    mocks.experimentList.mockImplementation(async () => ({
      experiments: [current],
      total: 1,
      limit: 20,
      offset: 0,
    }));
    mocks.units.mockImplementation(async (_id: string, params: { unit_ids?: string[] }) => {
      const rows = params.unit_ids
        ? units.filter((row) => params.unit_ids?.includes(row.id))
        : units;
      return {
        data: { units: rows, total: rows.length, limit: 20, offset: 0 },
        etag: `"experiment:${experimentId}:${current.record_revision}"`,
      };
    });
  };
}

export async function selectFile(name = 'data.csv'): Promise<void> {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: [new File(['a,b\n1,2'], name, { type: 'text/csv', lastModified: 5 })] },
  });
  await act(async () => {});
}

export async function chooseUnitDestination() {
  fireEvent.click(
    screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
  );
  fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
  fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));
  await screen.findByTestId('upload-destination-review');
}
