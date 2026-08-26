'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { formatComparisonError } from '@/features/comparison/lib/comparison-errors';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import type { CompareAlignment } from '../lib/compare-alignment';
import { alignmentRequestFields } from '../lib/compare-alignment';
import { shouldFallbackToRelativeAlignment } from '../lib/comparison-chart-options';

/**
 * The comparison request, and everything it can come back as.
 *
 * Lifted out of the view because it is the one genuinely stateful thing on this screen —
 * an abort per selection change, a debounce, and a silent retry on a different alignment —
 * and none of it is presentation.
 */

// Rapid add/remove of runs walks through intermediate selections, and each one used to
// fire its own compare POST that the API can shed under load (#549).
const COMPARISON_FETCH_DEBOUNCE_MS = 300;

export const CLOCK_ALIGNMENT_FALLBACK_NOTICE =
  'Clock time had no plottable timestamps in these runs, so this view fell back to elapsed hours from inoculation.';

export interface ComparisonRequestParams {
  runIds: readonly string[];
  /** The plotted metric codes. Empty asks the server for every metric these runs carry. */
  metrics: readonly string[];
  alignment: CompareAlignment;
  /**
   * Whether there is a question to ask yet.
   *
   * The plotted codes come from a catalog read that settles a beat after the first render,
   * and firing before it would send an *unfiltered* request — every metric of every run,
   * seventeen of them across a corpus cohort — for a figure that is replaced a moment
   * later by the filtered one.
   */
  enabled?: boolean;
}

export interface ComparisonData {
  comparison: RunComparisonResponse | null;
  loading: boolean;
  error: string | null;
  /** Set when a clock-time request came back unplottable and was retried on elapsed hours. */
  fallbackNotice: string | null;
  /** Refetch now, skipping the debounce — the banner's Retry and the error state's. */
  reload: () => void;
}

/**
 * Load the comparison for the current cohort.
 *
 * `onAlignmentFallback` is called when a clock-time request returns nothing plottable and
 * the elapsed-hours retry does: the alignment lives in the URL, so only the caller can
 * write it back.
 */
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
  const { alignment, enabled = true } = params;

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
            ...(metrics.length > 0 ? { metrics } : {}),
            ...alignmentRequestFields(mode),
          },
          { signal: controller.signal }
        );

      let response = await fetchFor(alignment);
      if (controller.signal.aborted) return;

      // Clock time is the one alignment a run can be unable to answer: most runs arrive as
      // a CSV of elapsed hours with no `ts_utc` at all, and an axis of nothing is not a
      // reading. The retry is silent, the fallback is not.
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
  }, [runKey, metricKey, alignment, enabled]);

  // Only parameter *changes* wait out the debounce; the first load — a mount from a
  // complete deep-link URL — fetches immediately.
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
