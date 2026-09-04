import type { SampleRead } from './validation/samples.schema';

export const MS_PER_HOUR = 3_600_000;

/**
 * Elapsed hours per sample id: the sample's own value when it has one, else its wall clock
 * measured from the run's origin. A sample timed by wall clock alone cannot be placed on an
 * elapsed-hours axis without that origin, so it is left out when there is none.
 */
export function sampleElapsedHours(
  samples: readonly SampleRead[],
  originMs: number | null
): Map<string, number> {
  const hoursById = new Map<string, number>();
  for (const sample of samples) {
    if (sample.sample_time_hours != null) {
      hoursById.set(sample.id, sample.sample_time_hours);
      continue;
    }
    if (!sample.sample_ts_utc || originMs === null || !Number.isFinite(originMs)) continue;
    const at = Date.parse(sample.sample_ts_utc);
    if (Number.isFinite(at)) hoursById.set(sample.id, (at - originMs) / MS_PER_HOUR);
  }
  return hoursById;
}
