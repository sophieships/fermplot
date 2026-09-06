import { SERIES_REPRESENTATION, SeriesRepresentationSchema } from '@/lib/validation/series.schema';
import { z } from 'zod';
import { RunDataRevisionSchema } from '@/lib/validation/common.schema';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';

export const ComparisonSnapshotSchema = z.object({
  series_representation: SeriesRepresentationSchema,
  input_revisions: z.array(RunDataRevisionSchema).min(1),
  catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
  fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
});

export type ComparisonSnapshot = z.infer<typeof ComparisonSnapshotSchema>;

export function comparisonSnapshot(comparison: RunComparisonResponse): ComparisonSnapshot {
  return {
    series_representation: SERIES_REPRESENTATION,
    input_revisions: comparison.input_revisions,
    catalog_fingerprint: comparison.catalog_fingerprint,
    fingerprint: comparison.fingerprint,
  };
}

export function comparisonShareUrl(url: string, comparison: RunComparisonResponse): string {
  const target = new URL(url);
  if (comparison.request.quality?.includes('bad')) target.searchParams.set('invalidated', '1');
  else target.searchParams.delete('invalidated');
  target.searchParams.set('snapshot', JSON.stringify(comparisonSnapshot(comparison)));
  return target.toString();
}

export function parseComparisonSnapshot(value: string | null): ComparisonSnapshot | undefined {
  if (value === null) return undefined;
  return ComparisonSnapshotSchema.parse(JSON.parse(value));
}
