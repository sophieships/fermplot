import { runListItemFixture } from '@/__tests__/fixtures/run';
import { fireEvent, screen } from '@testing-library/react';
import type { SourceFileBatch } from '@/lib/validation/source-file-batches.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

export const PROFILE = '22222222-2222-4222-8222-222222222222';
export const REVISION = '33333333-3333-4333-8333-333333333333';
export const BATCH = '99999999-9999-4999-8999-999999999999';
const AT = '2026-11-14T09:00:00Z';
export const RUN = '44444444-4444-4444-8444-444444444444';
export const RECEIPT = {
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

export const fileId = (index: number) =>
  `11111111-1111-4111-8111-${String(index).padStart(12, '0')}`;
export const staged = (names: string[], duplicate: string[] = []) => ({
  items: names.map((original_name, index) => ({
    id: fileId(index),
    original_name,
    duplicate: duplicate.includes(original_name) ? 'ingested' : null,
  })),
  next_cursor: null,
});
export const run = (id: string, name: string) => runListItemFixture({ id, name });

export function batchRead(over: Partial<SourceFileBatch> = {}): SourceFileBatch {
  return {
    id: BATCH,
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

export function approvedRevision(layout: LayoutFields) {
  return {
    id: REVISION,
    profile_id: PROFILE,
    revision_number: 2,
    state: 'approved',
    example_timezone: 'Europe/Berlin',
    proposed_by: 'Ada',
    proposed_at: AT,
    decided_by: 'Ada',
    decided_at: AT,
    layout,
    channels: {},
  };
}

export function profileRead() {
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
