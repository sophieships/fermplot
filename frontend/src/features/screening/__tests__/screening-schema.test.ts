import { describe, expect, it } from 'vitest';
import type { ScreeningBatch } from '@/lib/validation/screening.schema';
import {
  ScreeningBatchSchema,
  ScreeningMappingSchema,
  ScreeningPreviewSchema,
  ScreeningResultSchema,
} from '@/lib/validation/screening.schema';
import { batch, ids, preview, result } from './fixtures';

describe('screening responses', () => {
  it('accepts a preview that yielded no importable row', () => {
    const parsed = ScreeningPreviewSchema.parse(
      preview({ batch_id: null, state: null, expires_at: null, etag: null, row_count: 0 })
    );
    expect(parsed.batch_id).toBeNull();
  });

  it('accepts a sample-assay preview, which carries no culture plate map', () => {
    const parsed = ScreeningPreviewSchema.parse(preview({ mode: 'sample_assay:v1', plate: [] }));
    expect(parsed.plate).toEqual([]);
  });

  it('refuses a field the contract does not name, so a drifted response is not read', () => {
    expect(() =>
      ScreeningPreviewSchema.parse({ ...preview(), well_states: ['planned_unexecuted'] })
    ).toThrow();
  });

  it.each<[string, Partial<ScreeningBatch>]>([
    ['a control ETag that is not a screening import ETag', { etag: `"experiment:${ids.batch}:1"` }],
    ['a digest that is not 64 hex characters', { file_sha256: 'abc' }],
  ])('refuses %s', (_case, overrides) => {
    expect(() => ScreeningBatchSchema.parse(batch(overrides))).toThrow();
  });

  it('keeps the assay manifest that creates no run', () => {
    const parsed = ScreeningResultSchema.parse(
      result({
        mode: 'sample_assay:v1',
        study: {},
        counts: {
          rows: 4,
          runs_created: 0,
          runs_affected: 1,
          samples: 2,
          acquisitions: 4,
          assay_results: 8,
        },
      })
    );
    expect(parsed.manifest.counts.runs_created).toBe(0);
    expect(parsed.manifest.study).toEqual({});
  });

  it.each([
    ['good', true],
    ['suspect', true],
    ['bad', true],
    ['excellent', false],
    ['', false],
  ])('reads a mapping quality of %j as valid: %s', (quality, valid) => {
    const mapping = {
      mode: 'culture_endpoint:v1',
      plate_format: '96',
      columns: [{ column: 'OD600', measurement_type_id: ids.metric, unit_id: null }],
      timezone: null,
      method: null,
      quality,
    };
    expect(ScreeningMappingSchema.safeParse(mapping).success).toBe(valid);
  });
});
