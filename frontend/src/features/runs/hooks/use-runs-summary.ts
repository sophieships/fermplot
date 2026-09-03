'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { metricColumnParam, runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunSummaryEntry, RunSummaryResponse } from '@/lib/validation/runs.schema';
import { metricPreset } from '../lib/metric-presets';
import type { MetricColumn } from '../lib/metric-columns';

const HEADLINE_CANDIDATES = metricPreset('growth').members.join(',');

export interface RunsSummary {
  response?: RunSummaryResponse;
  byRun: ReadonlyMap<string, RunSummaryEntry>;
  loading: boolean;
}

const NO_ENTRIES: ReadonlyMap<string, RunSummaryEntry> = new Map();

export function useRunsSummary(
  runIds: readonly string[],
  metricColumns: readonly MetricColumn[]
): RunsSummary {
  // Stored with the key it answered for: otherwise the new page's rows commit one frame
  // before `loading` is set and every summary cell claims the summary could not be read.
  const [state, setState] = useState<{ key: string; response: RunSummaryResponse }>();
  const controllerRef = useRef<AbortController | null>(null);

  // Joined: a fresh array every render would refetch on every render.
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
        // Recorded against this key, so the cells say "could not be read" rather than spinning.
        setState({ key: requestKey, response: { columns: [], runs: [] } });
      });
    return () => controller.abort();
  }, [columnKey, idKey, requestKey]);

  const current = state?.key === requestKey ? state.response : undefined;

  const byRun = useMemo(() => {
    if (!current) return NO_ENTRIES;
    return new Map(current.runs.map((entry) => [entry.run_id, entry]));
  }, [current]);

  return { response: current, byRun, loading: current === undefined };
}
