import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import type {
  PublicationSourceStatus,
  ReportPublicationDetail,
  ReportPublicationReceipt,
} from '@/lib/api/endpoints/reports';
import { PublicationManifestSchema } from '@/lib/validation/reports.schema';

const FIXTURES = path.resolve(
  __dirname,
  '../../../../../docs/contracts/fixtures/report-publications'
);
export function manifestFixture(name = 'four-kinds') {
  const source = name === 'twenty-four-items' ? 'four-kinds' : name;
  const manifest = PublicationManifestSchema.parse(
    JSON.parse(readFileSync(path.join(FIXTURES, `${source}.json`), 'utf8'))
  );
  if (name !== 'twenty-four-items') return manifest;
  const copies = 6;
  return PublicationManifestSchema.parse({
    ...manifest,
    items: Array.from({ length: copies }, (_, copy) =>
      manifest.items.map((item) => ({
        ...structuredClone(item),
        position: copy * manifest.items.length + item.position,
        item_key: item.item_key.replace(/-1$/, `-${copy + 1}`),
        title: item.title.replace(/ 1$/, ` ${copy + 1}`),
      }))
    ).flat(),
    counts: {
      ...manifest.counts,
      items: manifest.counts.items * copies,
      chart_panels: manifest.counts.chart_panels * copies,
      retained_points: manifest.counts.retained_points * copies,
      payload_bytes: manifest.counts.payload_bytes * copies,
    },
  });
}

// The envelope follows test_report_publication_api.py's publication read assertions;
// its immutable content is the shared report-publications fixture, without live artifacts.
export function reportDetail(status: Partial<PublicationSourceStatus> = {}) {
  const manifest = manifestFixture();
  const bytes = Buffer.from(JSON.stringify(manifest));
  return {
    schema_version: 1,
    manifest,
    publication: {
      id: manifest.publication_id,
      board_id: manifest.board_id,
      board_revision: manifest.board_revision,
      edition_number: manifest.edition,
      title: manifest.title,
      mode: 'document',
      item_count: manifest.counts.items,
      chart_panel_count: manifest.counts.chart_panels,
      retained_point_count: manifest.counts.retained_points,
      catalogue_epoch: Number(manifest.evidence.catalogue_epoch),
      manifest_bytes: bytes.length,
      manifest_hash: createHash('sha256').update(bytes).digest('hex'),
      renderer_profile: manifest.renderer_profile,
      publisher: manifest.publisher,
      published_at: manifest.published_at,
      source_status: {
        source_state: 'current',
        definition_state: 'current',
        evidence_state: 'current',
        reasons: [],
        ...status,
      },
    },
  } satisfies ReportPublicationDetail;
}
export function versionedReport(status: Partial<PublicationSourceStatus> = {}) {
  const data = reportDetail(status);
  return { data, etag: `"report_publication:${data.publication.id}:1"` };
}
const RECEIPT = {
  receipt_id: '99999999-9999-4999-8999-999999999999',
  idempotency_key: 'ui-test',
  committed_at: '2026-09-06T00:00:00Z',
};
export function publishReceipt(): ReportPublicationReceipt {
  return {
    ...RECEIPT,
    operation: 'reports.publish',
    status_code: 201,
    result: {
      kind: 'report_publication',
      id: manifestFixture().publication_id,
      record_revision: '1',
    },
  };
}
