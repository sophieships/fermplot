'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  formatComparisonError,
  mostActionableComparisonError,
} from '@/features/comparison/lib/comparison-errors';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunComparisonMetric, RunComparisonResponse } from '@/lib/validation/runs.schema';
import { shouldFallbackToRelativeAlignment } from '../lib/comparison-chart-options';
import type { AlignmentMode, CompatibilityMode } from './use-comparison-params';

/**
 * The comparison request, and everything it can come back as.
 *
 * Lifted out of the view because it is the one genuinely stateful thing on this screen —
 * two requests raced against each other, an abort per keystroke, a debounce, and a
 * silent retry on a different alignment — and none of it is presentation.
 */

// Rapid add/remove of runs walks through intermediate selections, and each one
// used to fire its own compare POST that the API can shed under load (#549).
const COMPARISON_FETCH_DEBOUNCE_MS = 300;

export const RELATIVE_ALIGNMENT_FALLBACK_NOTICE =
  'Absolute time had no plottable timestamps, so this view switched to relative time.';

type ComparisonLoadResult = {
  available: RunComparisonMetric[];
  comparison: RunComparisonResponse;
};

type FallbackComparisonCache = {
  key: string;
  result: ComparisonLoadResult;
};

export interface ComparisonRequestParams {
  selectedRunIds: string[];
  selectedMetrics: string[];
  alignmentMode: AlignmentMode;
  eventAnchor: string;
  phaseFilter: string;
  requestedUnit: string;
  compatibilityMode: CompatibilityMode;
}

export interface ComparisonData {
  availableMetrics: RunComparisonMetric[];
  comparison: RunComparisonResponse | null;
  loading: boolean;
  error: string | null;
  /** Set when an absolute request came back unplottable and was retried as relative. */
  fallbackNotice: string | null;
  /** Refetch now, skipping the debounce. The explicit Retry, and the Compare button. */
  reload: () => void;
}

function comparisonFallbackKey(params: ComparisonRequestParams): string {
  return JSON.stringify({
    selectedRunIds: params.selectedRunIds,
    selectedMetrics: params.selectedMetrics,
    eventAnchor: params.eventAnchor.trim(),
    phaseFilter: params.phaseFilter.trim(),
    requestedUnit: params.requestedUnit.trim(),
    compatibilityMode: params.compatibilityMode,
  });
}

/**
 * Load the comparison for the current parameters.
 *
 * `onAlignmentFallback` is called when an absolute-time request returns nothing plottable
 * and the relative retry does: the alignment lives in the URL, so only the caller can
 * write it back.
 */
export function useComparisonData(
  params: ComparisonRequestParams,
  onAlignmentFallback: (mode: AlignmentMode) => void
): ComparisonData {
  const {
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    eventAnchor,
    phaseFilter,
    requestedUnit,
    compatibilityMode,
  } = params;

  const [availableMetrics, setAvailableMetrics] = useState<RunComparisonMetric[]>([]);
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);

  const controllerRef = useRef<AbortController | null>(null);
  const fallbackNoticeKeyRef = useRef<string | null>(null);
  const fallbackRelativeResultRef = useRef<FallbackComparisonCache | null>(null);
  // Through a ref so a caller may pass an inline callback without re-arming the fetch.
  const onFallbackRef = useRef(onAlignmentFallback);
  onFallbackRef.current = onAlignmentFallback;

  const load = useCallback(async () => {
    controllerRef.current?.abort();

    if (selectedRunIds.length === 0) {
      controllerRef.current = null;
      setComparison(null);
      setAvailableMetrics([]);
      setError(null);
      setFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    controllerRef.current = controller;
    const fallbackKey = comparisonFallbackKey({
      selectedRunIds,
      selectedMetrics,
      alignmentMode,
      eventAnchor,
      phaseFilter,
      requestedUnit,
      compatibilityMode,
    });
    const canReuseFallback =
      alignmentMode === 'relative' && fallbackNoticeKeyRef.current === fallbackKey;
    const cachedFallbackResult =
      canReuseFallback && fallbackRelativeResultRef.current?.key === fallbackKey
        ? fallbackRelativeResultRef.current.result
        : null;

    setError(null);
    if (!canReuseFallback) {
      setFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
    }
    if (cachedFallbackResult) {
      fallbackRelativeResultRef.current = null;
      setAvailableMetrics(cachedFallbackResult.available);
      setComparison(cachedFallbackResult.comparison);
      setLoading(false);
      return;
    }

    setLoading(true);
    const comparisonContext = {
      ...(eventAnchor.trim() ? { event_anchor: eventAnchor.trim() } : {}),
      ...(phaseFilter.trim() ? { phase_filter: phaseFilter.trim() } : {}),
      ...(requestedUnit.trim() ? { requested_unit: requestedUnit.trim() } : {}),
      ...(compatibilityMode === 'strict' ? { compatibility_mode: compatibilityMode } : {}),
    };

    try {
      async function fetchComparisonForAlignment(mode: 'absolute' | 'relative') {
        if (selectedMetrics.length === 0) {
          const response = await runsAPI.compare(
            { run_ids: selectedRunIds, alignment: mode, ...comparisonContext },
            { signal: controller.signal }
          );
          return { available: response.metrics, comparison: response };
        }

        const [availableResult, selectedResult] = await Promise.allSettled([
          runsAPI.compare(
            { run_ids: selectedRunIds, alignment: mode, ...comparisonContext },
            { signal: controller.signal }
          ),
          runsAPI.compare(
            {
              run_ids: selectedRunIds,
              metrics: selectedMetrics,
              alignment: mode,
              ...comparisonContext,
            },
            { signal: controller.signal }
          ),
        ]);

        if (selectedResult.status === 'rejected') {
          if (!controller.signal.aborted) {
            setAvailableMetrics(
              availableResult.status === 'fulfilled' ? availableResult.value.metrics : []
            );
          }
          // When both requests fail, surface whichever error carries the more
          // actionable strict-compat detail rather than always preferring selected.
          throw availableResult.status === 'rejected'
            ? mostActionableComparisonError(selectedResult.reason, availableResult.reason)
            : selectedResult.reason;
        }
        if (availableResult.status === 'rejected') {
          if (!controller.signal.aborted) setAvailableMetrics([]);
          throw availableResult.reason;
        }
        return {
          available: availableResult.value.metrics,
          comparison: selectedResult.value,
        };
      }

      let result = await fetchComparisonForAlignment(alignmentMode);
      if (controller.signal.aborted) return;

      if (alignmentMode === 'absolute' && shouldFallbackToRelativeAlignment(result.comparison)) {
        result = await fetchComparisonForAlignment('relative');
        if (controller.signal.aborted) return;
        fallbackNoticeKeyRef.current = fallbackKey;
        fallbackRelativeResultRef.current = { key: fallbackKey, result };
        setFallbackNotice(RELATIVE_ALIGNMENT_FALLBACK_NOTICE);
        onFallbackRef.current('relative');
      }

      setAvailableMetrics(result.available);
      setComparison(result.comparison);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'ComparisonView.loadComparison' });
      setComparison(null);
      setFallbackNotice(null);
      setError(formatComparisonError(err));
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    eventAnchor,
    phaseFilter,
    requestedUnit,
    compatibilityMode,
  ]);

  // Only parameter *changes* wait out the debounce; the first load (a mount from
  // a complete deep-link URL) fetches immediately.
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

  return { availableMetrics, comparison, loading, error, fallbackNotice, reload };
}
