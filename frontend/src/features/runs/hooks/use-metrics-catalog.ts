'use client';

import { useQuery } from '@tanstack/react-query';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { logError } from '@/lib/error-utils';

// 200 is the endpoint's ceiling (`Query(50, ge=1, le=200)`,
// `backend/app/api/endpoints/metrics.py`); asking for more is a 422.
const CATALOG_PAGE_SIZE = 200;

// No workspace in the key: metrics are global (`docs/contracts/workspace-ownership.md`).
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
