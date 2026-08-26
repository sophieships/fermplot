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
  // The response is stored *with* the key it answered for. Without that pairing the new
  // page's rows commit one frame before the effect below sets `loading`, and every
  // summary cell claims for that frame that the summary could not be read.
  const [state, setState] = useState<{ key: string; response: RunSummaryResponse }>();
  const controllerRef = useRef<AbortController | null>(null);

  // Joined rather than passed as arrays: the effect below compares its dependencies by
  // identity, and a fresh array every render would refetch on every render.
  const idKey = runIds.join(',');
  const columnKey = metricColumns
    .map((column) => metricColumnParam(column.code, column.aggregation))
    .join(',');
  const requestKey = `${idKey}|${columnKey}`;

  useEffect(() => {
    controllerRef.current?.abort();
    if (!idKey) {
      setState({ key: requestKey, response: { columns: [], runs: [] } });
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    runsAPI
      .summary(
        {
          ids: idKey.split(','),
          columns: columnKey ? columnKey.split(',') : undefined,
          sparkline: HEADLINE_CANDIDATES,
        },
        { signal: controller.signal }
      )
      .then((response) => {
        if (!controller.signal.aborted) setState({ key: requestKey, response });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        logError(error, { operation: 'fetchRunSummaries' });
        // Recorded against this key, so the cells say "could not be read" rather than
        // sitting on a spinner for a request that will not come back.
        setState({ key: requestKey, response: { columns: [], runs: [] } });
      });
    return () => controller.abort();
  }, [columnKey, idKey, requestKey]);

  const current = state?.key === requestKey ? state.response : undefined;

  const byRun = useMemo(() => {
    if (!current) return NO_ENTRIES;
    return new Map(current.runs.map((entry) => [entry.run_id, entry]));
  }, [current]);

  // Loading is "the answer on hand is not the answer to this question", which covers the
  // frame between a new page committing and its request being started.
  return { response: current, byRun, loading: current === undefined };
}
