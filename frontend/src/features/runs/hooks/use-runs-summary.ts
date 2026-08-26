'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { metricColumnParam, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/validation/runs.schema';
import { metricPreset } from '../lib/metric-presets';
import type { MetricColumn } from '../lib/metric-columns';

/**
 * The sparkline column's headline metric, as an ordered list of candidates.
 *
 * The Growth preset in its own order (`metric-presets.ts`): viable cell density first,
 * which is what the design's "VCD trend" column draws, then the metrics a run without
 * cell counting carries instead. The server picks the first candidate any run on the page
 * carries and reports which, so the column header names the metric it actually drew.
 */
const HEADLINE_CANDIDATES = metricPreset('growth').members.join(',');

export interface RunsSummary {
  response?: RunSummaryResponse;
  byRun: ReadonlyMap<string, RunSummaryEntry>;
  loading: boolean;
}

const NO_ENTRIES: ReadonlyMap<string, RunSummaryEntry> = new Map();

/**
 * One summary call per page of runs.
 *
 * Separate from the list request rather than folded into it, so the rows render as soon as
 * `GET /runs` answers and the quality, trend and metric cells fill in behind them — the
 * measurement scans are the expensive half, and they must not hold up the names.
 *
 * A failure leaves every summary cell as an em dash with a reason, not an error card: the
 * list is still readable without them.
 */
export function useRunsSummary(
  runIds: readonly string[],
  metricColumns: readonly MetricColumn[]
): RunsSummary {
  const [response, setResponse] = useState<RunSummaryResponse>();
  const [loading, setLoading] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);

  // Joined rather than passed as arrays: the effect below compares its dependencies by
  // identity, and a fresh array every render would refetch on every render.
  const idKey = runIds.join(',');
  const columnKey = metricColumns.map((column) => metricColumnParam(column.code, column.aggregation)).join(',');

  useEffect(() => {
    controllerRef.current?.abort();
    if (!idKey) {
      setResponse(undefined);
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    runsAPI
      .summary(
        {
          ids: idKey.split(','),
          columns: columnKey ? columnKey.split(',') : undefined,
          sparkline: HEADLINE_CANDIDATES,
        },
        { signal: controller.signal }
      )
      .then((payload) => {
        if (!controller.signal.aborted) setResponse(payload);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        logError(error, { operation: 'fetchRunSummaries' });
        setResponse(undefined);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [columnKey, idKey]);

  const byRun = useMemo(() => {
    if (!response) return NO_ENTRIES;
    return new Map(response.runs.map((entry) => [entry.run_id, entry]));
  }, [response]);

  return { response, byRun, loading };
}
