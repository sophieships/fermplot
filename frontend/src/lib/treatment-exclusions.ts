import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';

type SeriesExclusion = NonNullable<
  RunComparisonResponse['treatment_series']
>[number]['excluded_runs'][number];
type TimeExclusion = Extract<
  NonNullable<RunComparisonResponse['at_time_results']>[number],
  { treatment_id: string }
>['excluded_runs'][number];
type ExclusionReason = SeriesExclusion['reason'] | TimeExclusion['reason'];

export const exclusionReasonLabels: Readonly<Record<ExclusionReason, string>> = {
  missing_anchor: 'No anchor event',
  no_anchor: 'No anchor event',
  missing_absolute_timestamps: 'No timestamp',
  missing_relative_time: 'No elapsed time',
  multiple_series: 'Multiple series · withheld',
  incompatible_series: 'Incompatible series',
  no_readings: 'No usable readings',
  no_value: 'No usable value',
  out_of_tolerance: 'Nearest value too far',
  tie: 'Nearest values tied',
};

/** One run the server left out of a treatment result. The CSV exports write these keys. */
export interface TreatmentExclusion {
  run_id: string;
  run_name: string;
  reason: ExclusionReason;
}

export function comparisonRunNames({
  runs,
}: {
  runs: readonly { id: string; name: string }[];
}): ReadonlyMap<string, string> {
  const counts = new Map<string, number>();
  const positions = new Map<string, number>();
  for (const { name } of runs) counts.set(name, (counts.get(name) ?? 0) + 1);
  return new Map(
    runs.map(({ id, name }) => {
      const position = (positions.get(name) ?? 0) + 1;
      positions.set(name, position);
      return [id, counts.get(name) === 1 ? name : name + ' (' + position + ')'];
    })
  );
}

export function treatmentExclusions(
  excluded: readonly (SeriesExclusion | TimeExclusion)[],
  runNames: ReadonlyMap<string, string>
): TreatmentExclusion[] {
  return excluded.map(({ run_id, reason }) => ({
    run_id,
    run_name: runNames.get(run_id) ?? run_id,
    reason,
  }));
}
