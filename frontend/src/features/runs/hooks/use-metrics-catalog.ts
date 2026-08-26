'use client';

import { useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { logError } from '@/lib/error-utils';

/**
 * One page is the whole catalog: the reference is a few dozen metrics, not a data set.
 *
 * 200 is the endpoint's own ceiling (`Query(50, ge=1, le=200)`,
 * `backend/app/api/endpoints/metrics.py`); asking for more is a 422, not a bigger page.
 */
const CATALOG_PAGE_SIZE = 200;

/**
 * The metrics reference, for the one thing the run's own response cannot say: which
 * category a metric belongs to.
 *
 * `GET /runs/{id}/data` returns a variable's code, display name and unit — enough to plot
 * it, not enough to file it — so the picker's groups come from here.
 *
 * No workspace in the key: metrics are global (`docs/contracts/workspace-ownership.md`),
 * so one read serves every workspace a session touches. A failure leaves every metric
 * ungrouped under "Other" rather than emptying the picker.
 */
export function useMetricsCatalog() {
  return useQuery({
    queryKey: ['metrics-catalog', CATALOG_PAGE_SIZE],
    queryFn: async () => {
      try {
        return (await metricsAPI.list({ limit: CATALOG_PAGE_SIZE })).metrics;
      } catch (error) {
        logError(error, { operation: 'fetchMetricsCatalog' });
        throw error;
      }
    },
    staleTime: 5 * 60 * 1000,
  });
}
