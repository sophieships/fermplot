import { queryOptions } from '@tanstack/react-query';
import { type GasSeries, runGasAPI } from '@/lib/api/endpoints/run-gas';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import { runKeys } from './run-query-keys';

export const GAS_METRICS: Readonly<Record<string, string>> = {
  vessel_our: 'OUR',
  vessel_cer: 'CER',
  our: 'OUR',
  cer: 'CER',
  rq: 'RQ',
  o2_uptake_total: 'Cumulative O₂ uptake',
  co2_release_total: 'Cumulative CO₂ release',
  oxygen_transfer_capacity: 'Transfer capacity',
  kla: 'kLa (freshwater solubility at the calibration temperature and pressure)',
};

export function gasSeriesQuery(scopeKey: string, runId: string, revision?: DataRevision) {
  return queryOptions({
    queryKey: runKeys.gasSeries(scopeKey, runId, revision),
    queryFn: async ({ signal }) => {
      try {
        return { data: await runGasAPI.get(runId, { signal }), refusal: null };
      } catch (error) {
        const code = isAPIError(error) ? problemCode(error.body) : null;
        if (code !== 'gas_source_missing' && code !== 'gas_source_invalid') throw error;
        return { data: null, refusal: { code, message: getApiErrorMessage(error), error } };
      }
    },
  });
}

export function gasCurve(series: GasSeries) {
  const points = series.points.map(({ time_hours, value, reason }): [number, number | null] => [
    time_hours,
    reason ? null : value,
  ]);
  const count = points.length;
  return {
    points,
    toleranceHours: count > 1 ? (points[count - 1][0] - points[0][0]) / (2 * (count - 1)) : 0,
    gapSpans: [],
    flaggedPoints: series.points.flatMap(({ time_hours, value, flag, reason }) =>
      flag && !reason && value !== null ? [{ hours: time_hours, value, flag }] : []
    ),
  };
}
