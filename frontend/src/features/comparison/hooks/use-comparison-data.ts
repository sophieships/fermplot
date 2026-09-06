'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { formatComparisonError } from '@/features/comparison/lib/comparison-errors';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER } from '@/lib/quality';
import { logError } from '@/lib/error-utils';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import type { CompareAlignment } from '../lib/compare-alignment';
import { alignmentRequestFields } from '../lib/compare-alignment';
import { shouldFallbackToRelativeAlignment } from '../lib/comparison-chart-options';

// Rapid add/remove of runs walks through intermediate selections, and each one used to
// fire its own compare POST that the API can shed under load (#549).
const COMPARISON_FETCH_DEBOUNCE_MS = 300;

export const CLOCK_ALIGNMENT_FALLBACK_NOTICE =
  'Clock time had no plottable timestamps in these runs, so this view fell back to elapsed hours from inoculation.';

export interface ComparisonRequestParams {
  runIds: readonly string[];
  metrics: readonly string[];
  alignment: CompareAlignment;
  showInvalidated?: boolean;
  /** False until the plotted codes are known; firing earlier sends an unfiltered request for every metric. */
  enabled?: boolean;
}

export interface ComparisonData {
  comparison: RunComparisonResponse | null;
  loading: boolean;
  error: string | null;
  fallbackNotice: string | null;
  reload: () => void;
}

/** `onAlignmentFallback` fires when the clock-time request was empty and the elapsed-hours retry was not; the caller owns the URL. */
export function useComparisonData(
  params: ComparisonRequestParams,
  onAlignmentFallback: (alignment: CompareAlignment) => void
): ComparisonData {
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);

  const controllerRef = useRef<AbortController | null>(null);
  // Through a ref so a caller may pass an inline callback without re-arming the fetch.
  const onFallbackRef = useRef(onAlignmentFallback);
  onFallbackRef.current = onAlignmentFallback;

  // Joined, so an array rebuilt on every render of the view does not refetch.
  const runKey = params.runIds.join(',');
  const metricKey = params.metrics.join(',');
  const { alignment, enabled = true, showInvalidated = false } = params;

  const load = useCallback(async () => {
    controllerRef.current?.abort();
    const runIds = runKey === '' ? [] : runKey.split(',');
    const metrics = metricKey === '' ? [] : metricKey.split(',');

    if (runIds.length === 0 || !enabled) {
      controllerRef.current = null;
      setComparison(null);
      setError(null);
      setFallbackNotice(null);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    controllerRef.current = controller;
    setError(null);
    setFallbackNotice(null);
    setLoading(true);

    try {
      const fetchFor = (mode: CompareAlignment) =>
        runsAPI.compare(
          {
            run_ids: runIds,
            compatibility_mode: 'warn',
            quality: [...(showInvalidated ? DIAGNOSTIC_QUALITY_FILTER : DEFAULT_QUALITY_FILTER)],
            ...(metrics.length > 0 ? { metrics } : {}),
            ...alignmentRequestFields(mode),
          },
          { signal: controller.signal }
        );

      let response = await fetchFor(alignment);
      if (controller.signal.aborted) return;

      // Most runs carry no `ts_utc`, so clock time is the one alignment that can return nothing plottable.
      if (alignment === 'clock' && shouldFallbackToRelativeAlignment(response)) {
        response = await fetchFor('inoculation');
        if (controller.signal.aborted) return;
        setFallbackNotice(CLOCK_ALIGNMENT_FALLBACK_NOTICE);
        onFallbackRef.current('inoculation');
      }

      setComparison(response);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'CompareView.loadComparison' });
      setComparison(null);
      setFallbackNotice(null);
      setError(formatComparisonError(err));
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [runKey, metricKey, alignment, enabled, showInvalidated]);

  // Only parameter changes wait out the debounce; the first load fetches immediately.
  const fetchedOnceRef = useRef(false);
  useEffect(() => {
    const abortInFlight = () => controllerRef.current?.abort();
    if (!fetchedOnceRef.current) {
      fetchedOnceRef.current = true;
      void load();
      return abortInFlight;
    }
    const timer = setTimeout(() => void load(), COMPARISON_FETCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      abortInFlight();
    };
  }, [load]);

  const reload = useCallback(() => void load(), [load]);

  return { comparison, loading, error, fallbackNotice, reload };
}
