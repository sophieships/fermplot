'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  metricColumnParam,
  type RunSummaryEntry,
  type RunSummaryResponse,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { MetricColumn } from '../lib/metric-columns';
import { metricPreset } from '../lib/metric-presets';

const HEADLINE_CANDIDATES = metricPreset('growth').members.join(',');

export interface RunsSummary {
  response?: RunSummaryResponse;
  byRun: ReadonlyMap<string, RunSummaryEntry>;
  loading: boolean;
  error?: string;
  retry: () => void;
}

const EMPTY_SUMMARY: RunSummaryResponse = { sparkline_metric: null, columns: [], runs: [] };
const NO_ENTRIES: ReadonlyMap<string, RunSummaryEntry> = new Map();

export function useRunsSummary(
  runIds: readonly string[],
  metricColumns: readonly MetricColumn[]
): RunsSummary {
  // Stored with the key it answered for: otherwise the new page's rows commit one frame
  // before `loading` is set and every summary cell claims the summary could not be read.
  const [state, setState] = useState<{
    key: string;
    response?: RunSummaryResponse;
    error?: string;
  }>();
  const [attempt, setAttempt] = useState(0);
  const controllerRef = useRef<AbortController | null>(null);
  const retry = useCallback(() => {
    setState(undefined);
    setAttempt((n) => n + 1);
  }, []);

  // Joined: a fresh array every render would refetch on every render.
  const idKey = runIds.join(',');
  const columnKey = metricColumns
    .map((column) => metricColumnParam(column.code, column.aggregation))
    .join(',');
  const requestKey = `${idKey}|${columnKey}`;
  if (!idKey && state) setState(undefined);

  useEffect(() => {
    controllerRef.current?.abort();
    if (!idKey) return;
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
        setState({ key: requestKey, error: getApiErrorMessage(error) });
      });
    return () => controller.abort();
  }, [columnKey, idKey, requestKey, attempt]);

  const current = state?.key === requestKey ? state : undefined;
  const response = idKey ? current?.response : EMPTY_SUMMARY;

  const byRun = useMemo(() => {
    if (!response) return NO_ENTRIES;
    return new Map(response.runs.map((entry) => [entry.run_id, entry]));
  }, [response]);

  return {
    response,
    byRun,
    loading: Boolean(idKey) && current === undefined,
    error: current?.error,
    retry,
  };
}
