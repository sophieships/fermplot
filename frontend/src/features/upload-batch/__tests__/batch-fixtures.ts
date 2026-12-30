import { fireEvent, screen } from '@testing-library/react';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type {
  BatchFile,
  SourceFileBatch,
  SourceFileBatchReceipt,
  StagedSourceFile,
  StagedSourceFilePage,
} from '@/lib/api/endpoints/source-files';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import type { components } from '@/lib/api/generated/openapi';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

export const PROFILE = '22222222-2222-4222-8222-222222222222';
export const REVISION = '33333333-3333-4333-8333-333333333333';
export const BATCH = '99999999-9999-4999-8999-999999999999';
const AT = '2026-11-14T09:00:00Z';
export const RUN = '44444444-4444-4444-8444-444444444444';
export const RECEIPT: SourceFileBatchReceipt = {
  receipt_id: BATCH,
  operation: 'source_files.batch',
  idempotency_key: 'k',
  status_code: 201,
  committed_at: AT,
  result: { kind: 'source_file_batch', id: BATCH },
};
export const ELAPSED: LayoutFields = {
  columns: [{ role: 'time', time: { kind: 'elapsed', unit: 'h' } }],
};
export const CLOCK: LayoutFields = {
  columns: [{ role: 'time', time: { kind: 'timestamp', format: 'iso8601' } }],
};

export const fileId = (index: number) =>
  `11111111-1111-4111-8111-${String(index).padStart(12, '0')}`;
export function stagedFile(
  id: string,
  original_name: string,
  duplicate: StagedSourceFile['duplicate']
): StagedSourceFile {
  return {
    id,
    original_name,
    size_bytes: 128,
    sha256: 'a'.repeat(64),
    media_type: 'text/csv',
    staged_by: 'Ada',
    created_at: AT,
    expires_at: '2026-11-15T09:00:00Z',
    layout_fingerprint: null,
    duplicate,
  };
}

export const staged = (names: string[], duplicate: string[] = []): StagedSourceFilePage => ({
  schema_version: 1,
  items: names.map((name, index) =>
    stagedFile(fileId(index), name, duplicate.includes(name) ? 'ingested' : null)
  ),
  next_cursor: null,
});

export function batchFile(position: number, patch: Partial<BatchFile> = {}): BatchFile {
  return {
    position,
    source_file_id: fileId(position),
    filename: `f${position}.csv`,
    status: 'failed',
    run: null,
    run_id: null,
    destination: null,
    new_run_name: null,
    timezone: null,
    job_id: null,
    reason: null,
    ...patch,
  };
}

export const run = (id: string, name: string) => runListItemFixture({ id, name });

export function batchRead(over: Partial<SourceFileBatch> = {}): SourceFileBatch {
  return {
    id: BATCH,
    source_profile_revision_id: REVISION,
    pending: 0,
    ingesting: 0,
    ingested: 0,
    failed: 0,
    skipped: 0,
    reasons: [],
    files: [],
    ...over,
  };
}

export function approvedRevision(
  layout: LayoutFields
): components['schemas']['SourceProfileRevisionRead'] {
  return {
    id: REVISION,
    profile_id: PROFILE,
    revision_number: 2,
    state: 'approved',
    body_digest: 'a'.repeat(64),
    example_sha256: 'b'.repeat(64),
    preview_digest: 'c'.repeat(64),
    approved_preview_digest: 'c'.repeat(64),
    example_timezone: 'Europe/Berlin',
    proposed_by: 'Ada',
    proposed_at: AT,
    decided_by: 'Ada',
    decided_at: AT,
    layout,
    channels: {},
    sample_order: null,
    example_source_file_id: null,
    pinned_source_count: 0,
    stale_rules: [],
  };
}

export function profileRead(): SourceProfile {
  return {
    id: PROFILE,
    name: 'Bioreactor export',
    record_revision: 3,
    created_by: 'Ada',
    created_at: AT,
    retired_at: null,
    latest_approved_revision_id: REVISION,
    revisions: [],
  };
}

export const ingestButton = () => screen.getByRole('button', { name: /^Ingest \d+ files?$/ });

export async function fillTemplate(template: string) {
  fireEvent.change(await screen.findByRole('textbox', { name: 'File-name template' }), {
    target: { value: template },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Fill' }));
}

export async function fillCsv(text: string) {
  const file = new File([text], 'map.csv', { type: 'text/csv' });
  fireEvent.change(await screen.findByLabelText('Fill from CSV'), { target: { files: [file] } });
}

export const UNITS = '/api/experiments/{experiment_id}/design-units';

export function plannedUnit(id: string, label: string): PlannedUnit {
  return {
    id,
    label,
    position: 1,
    sample_role: 'treatment',
    design_role: 'factorial',
    replicate_kind: 'independent',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    current_run_id: null,
    retired_at: null,
  };
}

/** One page of a study's planned units, tagged with the study revision it was read at. */
export const unitPage = (units: PlannedUnit[], etag: string) =>
  jsonResponse({ units, total: units.length, limit: 200, offset: 0 }, { headers: { ETag: etag } });
