import { describe, expect, it } from 'vitest';
import {
  ScreeningBatchSchema,
  ScreeningPreviewSchema,
  ScreeningResultSchema,
} from '@/lib/validation/screening.schema';
import { batch, ids, preview, result } from './fixtures';

describe('screening response mirrors', () => {
  it('accepts the shapes the endpoints return', () => {
    expect(ScreeningPreviewSchema.parse(preview())).toMatchObject({ row_count: 2 });
    expect(ScreeningBatchSchema.parse(batch())).toMatchObject({ state: 'queued' });
    expect(ScreeningResultSchema.parse(result())).toMatchObject({ batch_id: ids.batch });
  });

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

  it('refuses a control ETag that is not a screening import ETag', () => {
    expect(() => ScreeningBatchSchema.parse(batch({ etag: `"experiment:${ids.batch}:1"` }))).toThrow();
  });

  it('refuses a digest that is not 64 hex characters', () => {
    expect(() => ScreeningBatchSchema.parse(batch({ file_sha256: 'abc' }))).toThrow();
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
});
