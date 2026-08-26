'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, type BoundedListResult, samplesAPI } from '@/lib/api/endpoints/samples';
import { logError } from '@/lib/error-utils';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';

export interface RunOverlayState {
  results: AssayResultRead[];
  samples: SampleRead[];
  resultTotal: number;
  sampleTotal: number;
  resultsTruncated: boolean;
  samplesTruncated: boolean;
  resultsUnavailable: boolean;
  samplesUnavailable: boolean;
}

export interface UseRunDataResult {
  data: RunDataResponse | null;
  overlay: RunOverlayState;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

const NO_OVERLAY: RunOverlayState = {
  results: [],
  samples: [],
  resultTotal: 0,
  sampleTotal: 0,
  resultsTruncated: false,
  samplesTruncated: false,
  resultsUnavailable: false,
  samplesUnavailable: false,
};

/** Whether any part of the assay overlay is missing or short. */
export function overlayIsIncomplete(overlay: RunOverlayState): boolean {
  return (
    overlay.resultsTruncated ||
    overlay.samplesTruncated ||
    overlay.resultsUnavailable ||
    overlay.samplesUnavailable
  );
}

/**
 * The Data tab's three reads: the curated series, and the offline results and samples the
 * panels draw as discrete markers.
 *
 * The overlay reads fail soft and say so, because they are an annotation of a chart that
 * is worth drawing without them — losing the assay markers must not lose the curves. The
 * series read is the tab, so its failure is the tab's.
 *
 * Generation-counted rather than abort-controlled for the series: `refreshKey` changes
 * when a curation action lands, and the answer to "which response is current" is the
 * newest request, not the un-aborted one.
 */
export function useRunData(runId: string, refreshKey: number): UseRunDataResult {
  const [data, setData] = useState<RunDataResponse | null>(null);
  const [overlay, setOverlay] = useState<RunOverlayState>(NO_OVERLAY);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const generationRef = useRef(0);

  const load = useCallback(async () => {
    const generation = ++generationRef.current;
    try {
      setLoading(true);
      setError(null);
      const [response, results, samples] = await Promise.all([
        runsAPI.getData(runId),
        assayResultsAPI
          .listAllRun(runId)
          .then((result) => ({ result, unavailable: false }))
          .catch((overlayError) => {
            logError(overlayError, { runId, operation: 'fetchAssayOverlay' });
            return {
              result: {
                items: [],
                total: 0,
                truncated: false,
              } satisfies BoundedListResult<AssayResultRead>,
              unavailable: true,
            };
          }),
        samplesAPI
          .listAllRun(runId)
          .then((result) => ({ result, unavailable: false }))
          .catch((overlayError) => {
            logError(overlayError, { runId, operation: 'fetchSampleOverlay' });
            return {
              result: {
                items: [],
                total: 0,
                truncated: false,
              } satisfies BoundedListResult<SampleRead>,
              unavailable: true,
            };
          }),
      ]);
      if (generation !== generationRef.current) return;

      setData(response);
      setOverlay({
        results: results.result.items,
        samples: samples.result.items,
        resultTotal: results.result.total,
        sampleTotal: samples.result.total,
        resultsTruncated: results.result.truncated,
        samplesTruncated: samples.result.truncated,
        resultsUnavailable: results.unavailable,
        samplesUnavailable: samples.unavailable,
      });
    } catch (err) {
      if (generation !== generationRef.current) return;
      logError(err, { runId, refreshKey, operation: 'fetchData' });
      setError(err instanceof Error ? err.message : 'Failed to load run data');
    } finally {
      if (generation === generationRef.current) setLoading(false);
    }
  }, [runId, refreshKey]);

  useEffect(() => {
    void load();
    return () => {
      generationRef.current += 1;
    };
  }, [load]);

  return { data, overlay, loading, error, reload: () => void load() };
}
