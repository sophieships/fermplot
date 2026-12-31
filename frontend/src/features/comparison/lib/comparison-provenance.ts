import { z } from 'zod';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { RunDataRevisionSchema } from '@/lib/validation/common.schema';
import { LIVE_SERIES_REPRESENTATION } from '@/lib/validation/runs.schema';
import { SERIES_REPRESENTATION } from '@/lib/validation/series.schema';
import { DEFAULT_COMPARE_ALIGNMENT, eventAlignmentId } from './compare-alignment';

export const ComparisonSnapshotSchema = z.object({
  series_representation: z.literal([SERIES_REPRESENTATION, LIVE_SERIES_REPRESENTATION]),
  input_revisions: z.array(RunDataRevisionSchema).min(1),
  // Links saved before comparisons carried a version omit it.
  calculation_version: z.int().positive().optional(),
  catalog_fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
  fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
});

export type ComparisonSnapshot = z.infer<typeof ComparisonSnapshotSchema>;
type LiveComparisonSnapshot = ReturnType<typeof comparisonSnapshot>;
/** What an export says it came from. A saved treatment comparison holds no series to represent. */
export type ComparisonProvenance = Omit<LiveComparisonSnapshot, 'series_representation'> &
  Partial<LiveComparisonSnapshot>;

export function comparisonSnapshot(comparison: RunComparisonResponse) {
  return {
    series_representation: comparison.series_representation,
    input_revisions: comparison.input_revisions,
    calculation_version: comparison.calculation_version,
    catalog_fingerprint: comparison.catalog_fingerprint,
    fingerprint: comparison.fingerprint,
  };
}

export function comparisonShareUrl(url: string, comparison: RunComparisonResponse): string {
  const target = new URL(url);
  const anchor = comparison.request.event_anchor_kind;
  const alignment =
    comparison.request.alignment === 'absolute'
      ? 'clock'
      : anchor
        ? eventAlignmentId(anchor)
        : anchor === null
          ? 'elapsed'
          : DEFAULT_COMPARE_ALIGNMENT;
  if (alignment === DEFAULT_COMPARE_ALIGNMENT) target.searchParams.delete('align');
  else target.searchParams.set('align', alignment);
  if (comparison.request.group_by === 'treatment') target.searchParams.set('group', 'treatment');
  else target.searchParams.delete('group');
  if (comparison.request.occurrence == null) target.searchParams.delete('occurrence');
  else target.searchParams.set('occurrence', String(comparison.request.occurrence));
  if (comparison.request.quality?.includes('bad')) target.searchParams.set('invalidated', '1');
  else target.searchParams.delete('invalidated');
  target.searchParams.set('snapshot', JSON.stringify(comparisonSnapshot(comparison)));
  return target.toString();
}

export function parseComparisonSnapshot(value: string | null): ComparisonSnapshot | undefined {
  if (value === null) return undefined;
  return ComparisonSnapshotSchema.parse(JSON.parse(value));
}
