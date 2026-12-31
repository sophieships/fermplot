import {
  type RefObject,
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { formatComparisonError } from '@/features/comparison/lib/comparison-errors';
import type { ComparisonSnapshot } from '@/features/comparison/lib/comparison-provenance';
import { type RunComparisonResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { logError } from '@/lib/error-utils';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER } from '@/lib/quality';
import {
  isNewerDataRevision,
  parseRunDataRevisionMessage,
  RUN_DATA_REVISION_CHANNEL,
} from '@/lib/run-data-revision-sync';
import { RunStatus } from '@/lib/run-status';
import type { DataRevision } from '@/lib/validation/common.schema';
import {
  type ComparisonGroup,
  MAX_COMPARISON_RUNS,
  type RunComparisonRequest,
} from '@/lib/validation/runs.schema';
import type { EventOccurrence } from '@/lib/validation/series.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import type { CompareAlignment } from '../lib/compare-alignment';
import { alignmentRequestFields } from '../lib/compare-alignment';
import {
  clockSpanFallbackNotice,
  shouldFallbackToRelativeAlignment,
} from '../lib/comparison-chart-options';

// Rapid add/remove walks intermediate selections that can exhaust the comparison rate limit (#549).
const COMPARISON_FETCH_DEBOUNCE_MS = 300;
// Drawing a large comparison blocks the main thread for up to a second (#556), and edits made
// while it is drawn arrive together once it finishes; a fetch inside this window after a chart
// commit would send one of those intermediate selections.
const COMPARISON_SETTLE_MS = 1000;

export const CLOCK_ALIGNMENT_FALLBACK_NOTICE =
  'Clock time had no plottable timestamps in these runs, so this view fell back to elapsed hours from inoculation.';

export interface ComparisonRequestParams {
  runIds: readonly string[];
  metrics: readonly string[];
  atTimes?: RunComparisonRequest['at_times'];
  alignment: CompareAlignment;
  group?: ComparisonGroup;
  showMembers?: boolean;
  occurrence?: EventOccurrence;
  showInvalidated?: boolean;
  /** False until the plotted codes are known; firing earlier sends an unfiltered request for every metric. */
  snapshot?: ComparisonSnapshot;
  enabled?: boolean;
}

export interface ComparisonData {
  comparison: RunComparisonResponse | null;
  loading: boolean;
  error: string | null;
  fallbackNotice: string | null;
  reload: () => void;
}

export type PinnedSnapshotRef = RefObject<ComparisonSnapshot | undefined>;

/** Held through every outcome of a load; only an explicit reload or a changed link releases it. */
export function usePinnedSnapshot(snapshot: ComparisonSnapshot | undefined): PinnedSnapshotRef {
  const pinnedSnapshotRef = useRef(snapshot);
  useEffect(() => {
    pinnedSnapshotRef.current = snapshot;
  }, [snapshot]);
  return pinnedSnapshotRef;
}

export function useComparisonData(
  params: ComparisonRequestParams,
  pinnedSnapshotRef: PinnedSnapshotRef,
  onAlignmentFallback: (alignment: CompareAlignment) => void
): ComparisonData {
  const { scopeKey } = useCurrentUser();
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const generationRef = useRef(0);
  const observedRef = useRef(new Map<string, DataRevision>());
  // The request a fallback handed back to the URL: the load of exactly that request keeps the notice.
  const keepNoticeForRef = useRef<string | null>(null);
  const onFallbackRef = useRef(onAlignmentFallback);
  onFallbackRef.current = onAlignmentFallback;

  const runKey = params.runIds.join(',');
  const metricKey = params.metrics.join(',');
  const atTimesKey = JSON.stringify(params.atTimes ?? []);
  const {
    alignment,
    group,
    occurrence,
    enabled = true,
    snapshot,
    showInvalidated = false,
  } = params;
  const snapshotKey = snapshot?.fingerprint;
  const wantsMembers =
    group === 'treatment' &&
    (params.runIds.length <= MAX_COMPARISON_RUNS || !!params.showMembers || !!snapshot);
  const membersRequested = useRef(false);

  useEffect(() => {
    observedRef.current.clear();
  }, [scopeKey]);

  const load = useCallback(async () => {
    const generation = ++generationRef.current;
    controllerRef.current?.abort();
    const runIds = runKey === '' ? [] : runKey.split(',');
    const atTimes: NonNullable<RunComparisonRequest['at_times']> = JSON.parse(atTimesKey);
    const metrics = metricKey ? metricKey.split(',') : [];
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
    const superseded = () => controller.signal.aborted || generation !== generationRef.current;
    const pinned = pinnedSnapshotRef.current;
    setError(null);
    if (keepNoticeForRef.current !== `${runKey}|${metricKey}|${showInvalidated}|${alignment}`)
      setFallbackNotice(null);
    keepNoticeForRef.current = null;
    setLoading(true);

    try {
      const discover = async () => {
        const [page, first] = await Promise.all([
          runsAPI.list(
            { ids: runIds, status: Object.values(RunStatus), limit: runIds.length, offset: 0 },
            { signal: controller.signal }
          ),
          runsAPI.get(runIds[0], { signal: controller.signal }),
        ]);
        const revisions = new Map(page.runs.map((run) => [run.id, run.data_revision]));
        return {
          expected_revisions: runIds.map((runId) => {
            const revision = revisions.get(runId);
            if (revision === undefined)
              throw new Error('One of the selected runs is no longer available.');
            return { run_id: runId, expected_data_revision: revision };
          }),
          expected_catalog_fingerprint: first.catalog_fingerprint,
        };
      };
      let identity = pinned
        ? {
            expected_revisions: pinned.input_revisions.map((run) => ({
              run_id: run.run_id,
              expected_data_revision: run.data_revision,
            })),
            expected_catalog_fingerprint: pinned.catalog_fingerprint,
          }
        : await discover();
      if (superseded()) return;

      const includeMembers = membersRequested.current;
      const fetchFor = (mode: CompareAlignment, include_members = includeMembers) =>
        runsAPI.compare(
          {
            run_ids: runIds,
            compatibility_mode: 'warn',
            quality: [...(showInvalidated ? DIAGNOSTIC_QUALITY_FILTER : DEFAULT_QUALITY_FILTER)],
            ...identity,
            group_by: group,
            ...(group === 'treatment' ? { max_points_per_series: 300 } : {}),
            ...(include_members ? { include_members } : {}),
            ...(metrics.length > 0 ? { metrics } : {}),
            ...(atTimes.length > 0 ? { at_times: atTimes } : {}),
            ...alignmentRequestFields(mode, mode === alignment ? occurrence : undefined),
          },
          { signal: controller.signal }
        );

      let response: RunComparisonResponse;
      try {
        response = await fetchFor(alignment);
      } catch (caught) {
        if (superseded()) return;
        if (
          !isAPIError(caught) ||
          caught.status !== 409 ||
          problemCode(caught.body) !== 'comparison_revision_mismatch'
        )
          throw caught;
        if (pinned)
          throw new Error('This shared comparison is out of date. Retry to load the current data.');
        identity = await discover();
        if (superseded()) return;
        response = await fetchFor(alignment);
      }
      if (superseded()) return;
      if (pinned && includeMembers && response.fingerprint !== pinned.fingerprint) {
        // Links pinned without members include that setting in their fingerprint.
        const pinnedResponse = await fetchFor(alignment, false);
        if (superseded()) return;
        response = {
          ...pinnedResponse,
          series: response.series,
          assay_series: response.assay_series,
        };
      }
      if (pinned && response.fingerprint !== pinned.fingerprint) {
        throw new Error(
          'This shared comparison no longer matches its saved parameters. Refresh to load the current comparison.'
        );
      }

      const clockNotice =
        alignment !== 'clock' || metricKey === ''
          ? null
          : shouldFallbackToRelativeAlignment(response)
            ? CLOCK_ALIGNMENT_FALLBACK_NOTICE
            : clockSpanFallbackNotice(response);
      if (clockNotice) {
        response = await fetchFor('inoculation');
        if (superseded()) return;
        setFallbackNotice(clockNotice);
        keepNoticeForRef.current = `${runKey}|${metricKey}|${showInvalidated}|inoculation`;
        onFallbackRef.current('inoculation');
      }
      // Inputs older than a revision already seen mean a newer load is under way; keep the chart it will replace.
      if (
        response.input_revisions.some((item) => {
          const observed = observedRef.current.get(item.run_id);
          return observed !== undefined && isNewerDataRevision(observed, item.data_revision);
        })
      ) {
        return;
      }
      for (const item of response.input_revisions)
        observedRef.current.set(item.run_id, item.data_revision);
      setComparison(response);
    } catch (caught) {
      if (superseded()) return;
      logError(caught, { context: 'CompareView.loadComparison', scopeKey, snapshotKey });
      setFallbackNotice(null);
      setError(formatComparisonError(caught));
    } finally {
      if (controllerRef.current === controller) {
        controllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [
    runKey,
    metricKey,
    alignment,
    group,
    occurrence,
    enabled,
    scopeKey,
    snapshotKey,
    showInvalidated,
    atTimesKey,
    pinnedSnapshotRef,
  ]);

  // A layout effect of this hook runs after the charts' own layout-phase updates below it, so
  // the time it records is the end of the draw, not the start.
  const committedAtRef = useRef(Number.NEGATIVE_INFINITY);
  useLayoutEffect(() => {
    if (comparison) committedAtRef.current = Date.now();
  }, [comparison]);

  const fetchedOnceRef = useRef(false);
  const resetSelection = useEffectEvent(() => {
    membersRequested.current = wantsMembers;
    setComparison(null);
  });
  useEffect(() => {
    resetSelection();
    const abortInFlight = () => controllerRef.current?.abort();
    if (!fetchedOnceRef.current) {
      // Waiting for the initial metric list is not an edit to debounce.
      fetchedOnceRef.current = enabled || runKey === '';
      void load();
      return abortInFlight;
    }
    setLoading(enabled && runKey !== '');
    const settledIn = committedAtRef.current + COMPARISON_SETTLE_MS - Date.now();
    const timer = setTimeout(() => void load(), Math.max(COMPARISON_FETCH_DEBOUNCE_MS, settledIn));
    return () => {
      clearTimeout(timer);
      abortInFlight();
    };
  }, [load, enabled, runKey]);

  // Hiding the traces is a display change. Keep both the chart and its member data
  // until the selection changes, even if the user hides them during the first fetch.
  useEffect(() => {
    if (!comparison || !wantsMembers || membersRequested.current) return;
    membersRequested.current = true;
    void load();
  }, [comparison, wantsMembers, load]);

  useEffect(() => {
    const revalidate = () => {
      if (!pinnedSnapshotRef.current) void load();
    };
    window.addEventListener('focus', revalidate);
    window.addEventListener('online', revalidate);
    const channel =
      typeof BroadcastChannel === 'undefined'
        ? null
        : new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
    if (channel)
      channel.onmessage = (event) => {
        // Recording the revision would discard a pinned response still in flight as outdated.
        if (pinnedSnapshotRef.current) return;
        const message = parseRunDataRevisionMessage(event.data);
        if (!message || message.scopeKey !== scopeKey || !runKey.split(',').includes(message.runId))
          return;
        const previous = observedRef.current.get(message.runId);
        if (previous && !isNewerDataRevision(message.dataRevision, previous)) return;
        observedRef.current.set(message.runId, message.dataRevision);
        revalidate();
      };
    return () => {
      channel?.close();
      window.removeEventListener('focus', revalidate);
      window.removeEventListener('online', revalidate);
    };
  }, [load, scopeKey, runKey, pinnedSnapshotRef]);

  const reload = useCallback(() => {
    pinnedSnapshotRef.current = undefined;
    void load();
  }, [load, pinnedSnapshotRef]);
  return { comparison, loading, error, fallbackNotice, reload };
}
