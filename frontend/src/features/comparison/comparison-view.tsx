'use client';

import {
  IconArrowsJoin,
  IconChartLine,
  IconClock,
  IconLayoutGrid,
  IconRefresh,
  IconX,
} from '@tabler/icons-react';
import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useDebounce } from 'use-debounce';
import { EmptyState } from '@/components/empty-state';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge, StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Toggle } from '@/components/ui/toggle';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { type ChartTheme, useChartTheme } from '@/lib/chart-theme';
import { logError } from '@/lib/error-utils';
import type {
  RunComparisonMetric,
  RunComparisonResponse,
  RunSummary,
} from '@/lib/validation/runs.schema';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { ComparisonEmptyResult } from './components/comparison-empty-result';
import { useComparisonParams } from './hooks/use-comparison-params';
import { useRunColorSlots } from './hooks/use-run-color-slots';
import {
  comparisonSeriesTableRows,
  metricLabel,
  shouldFallbackToRelativeAlignment,
} from './lib/comparison-chart-options';
import { comparisonEmptyState } from './lib/comparison-empty-state';
import {
  type ComparisonWarningGroup,
  groupComparisonWarnings,
  withRunNames,
} from './lib/comparison-warnings';
import { runColor } from './lib/run-color-slots';

// ECharts and react-window were 211 kB of the /analytics/compare first load.
// The run picker and the metric selector are usable long before a comparison
// resolves, so the plotting code arrives on demand instead.
const ComparisonChart = dynamic(
  () => import('./components/comparison-charts').then((m) => m.ComparisonChart),
  { ssr: false, loading: () => <Skeleton className="h-[420px] w-full" /> }
);

const SmallMultiplesGrid = dynamic(
  () => import('./components/comparison-charts').then((m) => m.SmallMultiplesGrid),
  { ssr: false, loading: () => <Skeleton className="h-[600px] w-full" /> }
);

const RUN_SELECTOR_PAGE_SIZE = 50;
// Rapid add/remove of runs walks through intermediate selections, and each one
// used to fire its own compare POST that the API can shed under load (#549).
const COMPARISON_FETCH_DEBOUNCE_MS = 300;
// `data-[state=on]:bg-accent` alone is indistinguishable from the card behind it in
// both themes, so a segmented control looked like it had no selection at all.
const SEGMENTED_TOGGLE_CLASS =
  'data-[state=on]:bg-primary data-[state=on]:text-primary-foreground data-[state=on]:shadow-sm';
const RELATIVE_ALIGNMENT_FALLBACK_NOTICE =
  'Absolute time had no plottable timestamps, so this view switched to relative time.';

type ComparisonLoadResult = {
  available: RunComparisonMetric[];
  comparison: RunComparisonResponse;
};

type FallbackComparisonCache = {
  key: string;
  result: ComparisonLoadResult;
};

function RunSelectorRow({
  run,
  isSelected,
  onToggle,
  disabled,
}: {
  run: RunSummary;
  isSelected: boolean;
  onToggle: (id: string) => void;
  disabled: boolean;
}) {
  return (
    <label
      data-testid="run-selector-row"
      className="flex min-w-0 cursor-pointer items-center gap-2 rounded-md px-3 py-2 hover:bg-muted/50 has-disabled:cursor-not-allowed has-disabled:opacity-50"
    >
      <input
        type="checkbox"
        checked={isSelected}
        disabled={disabled}
        onChange={() => onToggle(String(run.id))}
        className="shrink-0"
      />
      <span className="text-sm font-medium truncate">{run.name}</span>
      {run.status && <StatusBadge status={run.status} className="text-xs shrink-0" />}
    </label>
  );
}

function comparisonFallbackKey({
  selectedRunIds,
  selectedMetrics,
  eventAnchor,
  phaseFilter,
  requestedUnit,
  compatibilityMode,
}: {
  selectedRunIds: string[];
  selectedMetrics: string[];
  eventAnchor: string;
  phaseFilter: string;
  requestedUnit: string;
  compatibilityMode: 'warn' | 'strict';
}): string {
  return JSON.stringify({
    selectedRunIds,
    selectedMetrics,
    eventAnchor: eventAnchor.trim(),
    phaseFilter: phaseFilter.trim(),
    requestedUnit: requestedUnit.trim(),
    compatibilityMode,
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const DEFAULT_STRICT_COMPATIBILITY_MESSAGE = 'Comparison compatibility check failed';
const INVALID_COMPARISON_REQUEST_MESSAGE = 'Invalid comparison request';

/** Render a single detail entry (a strict warning or FastAPI validation error) to text. */
function formatDetailEntry(entry: unknown): string | null {
  if (typeof entry === 'string') return entry || null;
  if (!isRecord(entry)) return null;
  const code = typeof entry.code === 'string' ? entry.code : null;
  // FastAPI validation errors expose `msg`; strict warnings expose `message`.
  const message =
    typeof entry.message === 'string'
      ? entry.message
      : typeof entry.msg === 'string'
        ? entry.msg
        : null;
  if (code && message) return `${code}: ${message}`;
  return message ?? code;
}

function collectDetailEntries(entries: unknown[]): string[] {
  return entries.map(formatDetailEntry).filter((entry): entry is string => Boolean(entry));
}

function formatStrictComparisonError(err: unknown): string | null {
  if (!isAPIError(err) || !isRecord(err.body)) return null;
  const detail = err.body.detail;

  // Object detail: the structured strict-mode payload {message, warnings: [...]}.
  if (isRecord(detail)) {
    const message =
      typeof detail.message === 'string' && detail.message
        ? detail.message
        : DEFAULT_STRICT_COMPATIBILITY_MESSAGE;
    const warnings = Array.isArray(detail.warnings) ? collectDetailEntries(detail.warnings) : [];
    return warnings.length > 0 ? `${message}: ${warnings.join('; ')}` : message;
  }

  // Array detail comes from FastAPI request validation, not the strict-compat
  // check (which is always object-shaped), so use a neutral request prefix.
  if (Array.isArray(detail)) {
    const entries = collectDetailEntries(detail);
    return entries.length > 0
      ? `${INVALID_COMPARISON_REQUEST_MESSAGE}: ${entries.join('; ')}`
      : null;
  }

  // String detail: a plain HTTPException message.
  if (typeof detail === 'string' && detail) {
    return detail;
  }

  return null;
}

function formatComparisonError(err: unknown): string {
  return (
    formatStrictComparisonError(err) ??
    (err instanceof Error ? err.message : 'Failed to load comparison')
  );
}

/**
 * Choose the error to surface when both comparison requests fail.
 *
 * The selected-metrics request is what the user asked for, so its error wins by
 * default. But when only the available-metrics request carries a structured API
 * detail body, prefer it so those actionable diagnostics are not lost.
 */
export function mostActionableComparisonError(
  selectedReason: unknown,
  availableReason: unknown
): unknown {
  if (formatStrictComparisonError(selectedReason) !== null) return selectedReason;
  if (formatStrictComparisonError(availableReason) !== null) return availableReason;
  return selectedReason;
}

function ComparisonWarningCard({ group }: { group: ComparisonWarningGroup }) {
  const [open, setOpen] = useState(false);

  return (
    <Alert
      // Decimation is information -- the server kept the extrema and said so --
      // while every other code reports something the data itself is missing.
      variant={group.code === 'series_downsampled' ? 'info' : 'warning'}
      className="px-3 py-2"
      data-testid={`comparison-warning-${group.code}`}
      data-warning-count={group.count}
    >
      <AlertTitle>{group.label}</AlertTitle>
      <AlertDescription className="block">{group.summary}</AlertDescription>
      {group.details.length > 0 && (
        <Collapsible open={open} onOpenChange={setOpen} className="col-start-2">
          <CollapsibleTrigger className="mt-1 inline-flex items-center gap-1 text-xs font-medium underline underline-offset-2 hover:no-underline">
            {open ? 'Hide details' : 'Show details'}
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul
              className="mt-2 max-h-48 list-disc space-y-1 overflow-y-auto pl-4 text-xs"
              data-testid={`comparison-warning-details-${group.code}`}
            >
              {group.details.map((detail, index) => (
                // Messages repeat across runs, so position is the only stable key.
                <li key={`${group.code}-${index}`}>{detail}</li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      )}
    </Alert>
  );
}

function ComparisonWarnings({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: ReadonlyMap<string, string>;
}) {
  const groups = useMemo(
    () => groupComparisonWarnings(comparison, runNames),
    [comparison, runNames]
  );
  if (groups.length === 0) return null;

  return (
    <div className="space-y-2" data-testid="comparison-warnings">
      {groups.map((group) => (
        <ComparisonWarningCard key={group.code} group={group} />
      ))}
    </div>
  );
}

function MissingSeriesSummary({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
}) {
  if (comparison.missing_series.length === 0) return null;

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-t px-4 py-3 text-xs text-muted-foreground"
      data-testid="missing-series-list"
    >
      <span className="font-medium text-foreground">
        {comparison.missing_series.length} missing series
      </span>
      {comparison.missing_series.map((item) => (
        <Badge key={`${item.run_id}-${item.variable_name}`} variant="outline" className="text-xs">
          {runNames.get(item.run_id) ?? item.run_id}: {item.variable_name}
        </Badge>
      ))}
    </div>
  );
}

function ComparisonResultsTable({
  comparison,
  runNames,
  runSlots,
  theme,
}: {
  comparison: RunComparisonResponse;
  runNames: Map<string, string>;
  runSlots: ReadonlyMap<string, number>;
  theme: ChartTheme;
}) {
  const rows = comparisonSeriesTableRows(comparison, runNames);

  return (
    <div className="overflow-x-auto" data-testid="comparison-series-table">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Metric</TableHead>
            <TableHead>Unit</TableHead>
            <TableHead className="text-right">Plotted</TableHead>
            <TableHead className="text-right">Raw</TableHead>
            <TableHead className="text-right">Latest</TableHead>
            <TableHead>Quality</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.key}>
              <TableCell className="max-w-56 font-medium">
                <span className="flex min-w-0 items-center gap-2">
                  {/* The run's chart colour, so a row can be matched to a curve. */}
                  <span
                    aria-hidden="true"
                    data-testid={`comparison-run-swatch-${row.runId}`}
                    className="size-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: runColor(theme, runSlots, row.runId) }}
                  />
                  <span className="truncate">{row.runName}</span>
                </span>
              </TableCell>
              <TableCell>{row.metricName}</TableCell>
              <TableCell>{row.unit ?? '--'}</TableCell>
              <TableCell className="text-right">{row.plottedPoints}</TableCell>
              <TableCell className="text-right">{row.rawPoints}</TableCell>
              <TableCell className="text-right">{row.latestLabel}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {row.qualitySummary}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default function ComparisonView() {
  const {
    selectedRunIds,
    selectedMetrics,
    alignmentMode,
    viewMode,
    addRun,
    removeRun,
    toggleMetric,
    setAlignmentMode,
    setViewMode,
    updateParams,
    compatibilityMode,
    setCompatibilityMode,
    eventAnchor,
    phaseFilter,
    requestedUnit,
    setContext,
  } = useComparisonParams();

  const [allRuns, setAllRuns] = useState<RunSummary[]>([]);
  const [runCache, setRunCache] = useState<Map<string, RunSummary>>(new Map());
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsOffset, setRunsOffset] = useState(0);
  const [availableMetrics, setAvailableMetrics] = useState<RunComparisonMetric[]>([]);
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);
  const [alignmentFallbackNotice, setAlignmentFallbackNotice] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search, 300);
  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  // The URL owns the Context values so they survive a reload or a shared link; the
  // draft exists only so typing does not push a history entry per keystroke.
  const urlContext = useMemo(
    () => ({ eventAnchor, phaseFilter, requestedUnit }),
    [eventAnchor, phaseFilter, requestedUnit]
  );
  const [contextDraft, setContextDraft] = useState(urlContext);
  const [debouncedContextDraft] = useDebounce(contextDraft, 300);
  const lastPushedContextRef = useRef(urlContext);
  const runsRequestControllerRef = useRef<AbortController | null>(null);
  const comparisonRequestControllerRef = useRef<AbortController | null>(null);
  const setAlignmentModeRef = useRef(setAlignmentMode);
  const setContextRef = useRef(setContext);
  const fallbackNoticeKeyRef = useRef<string | null>(null);
  const fallbackRelativeResultRef = useRef<FallbackComparisonCache | null>(null);

  const loadRuns = useCallback(async () => {
    runsRequestControllerRef.current?.abort();
    const controller = new AbortController();
    runsRequestControllerRef.current = controller;
    setLoadError(null);
    setLoading(true);
    try {
      const response = await runsAPI.list(
        {
          limit: RUN_SELECTOR_PAGE_SIZE,
          offset: runsOffset,
          ...(debouncedSearch.trim() ? { search: debouncedSearch.trim() } : {}),
        },
        { signal: controller.signal }
      );
      if (controller.signal.aborted) return;
      if (response.total > 0 && runsOffset >= response.total) {
        setRunsOffset(
          Math.floor((response.total - 1) / RUN_SELECTOR_PAGE_SIZE) * RUN_SELECTOR_PAGE_SIZE
        );
        return;
      }
      setAllRuns(response.runs ?? []);
      setRunsTotal(response.total);
      setRunCache((previous) => {
        const next = new Map(previous);
        for (const run of response.runs) next.set(String(run.id), run);
        return next;
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'ComparisonView.loadRuns' });
      setLoadError(err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      if (runsRequestControllerRef.current === controller) {
        runsRequestControllerRef.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
  }, [debouncedSearch, runsOffset]);

  useEffect(() => {
    void loadRuns();
    return () => runsRequestControllerRef.current?.abort();
  }, [loadRuns]);

  useEffect(() => {
    setAlignmentModeRef.current = setAlignmentMode;
  }, [setAlignmentMode]);

  useEffect(() => {
    setContextRef.current = setContext;
  }, [setContext]);

  // Settled edits go to the URL.
  useEffect(() => {
    const pushed = lastPushedContextRef.current;
    if (
      debouncedContextDraft.eventAnchor === pushed.eventAnchor &&
      debouncedContextDraft.phaseFilter === pushed.phaseFilter &&
      debouncedContextDraft.requestedUnit === pushed.requestedUnit
    ) {
      return;
    }
    lastPushedContextRef.current = debouncedContextDraft;
    setContextRef.current(debouncedContextDraft);
  }, [debouncedContextDraft]);

  // A URL that changed elsewhere (back, forward, a pasted link) wins over the draft.
  useEffect(() => {
    const pushed = lastPushedContextRef.current;
    if (
      urlContext.eventAnchor === pushed.eventAnchor &&
      urlContext.phaseFilter === pushed.phaseFilter &&
      urlContext.requestedUnit === pushed.requestedUnit
    ) {
      return;
    }
    lastPushedContextRef.current = urlContext;
    setContextDraft(urlContext);
  }, [urlContext]);

  const loadComparison = useCallback(async () => {
    comparisonRequestControllerRef.current?.abort();

    if (selectedRunIds.length === 0) {
      comparisonRequestControllerRef.current = null;
      setComparison(null);
      setAvailableMetrics([]);
      setComparisonError(null);
      setAlignmentFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
      setComparisonLoading(false);
      return;
    }

    const controller = new AbortController();
    comparisonRequestControllerRef.current = controller;
    const fallbackKey = comparisonFallbackKey({
      selectedRunIds,
      selectedMetrics,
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

    setComparisonError(null);
    if (!canReuseFallback) {
      setAlignmentFallbackNotice(null);
      fallbackNoticeKeyRef.current = null;
      fallbackRelativeResultRef.current = null;
    }
    if (cachedFallbackResult) {
      fallbackRelativeResultRef.current = null;
      setAvailableMetrics(cachedFallbackResult.available);
      setComparison(cachedFallbackResult.comparison);
      setComparisonLoading(false);
      return;
    }

    setComparisonLoading(true);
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
            {
              run_ids: selectedRunIds,
              alignment: mode,
              ...comparisonContext,
            },
            { signal: controller.signal }
          );
          return { available: response.metrics, comparison: response };
        }

        const [availableResult, selectedResult] = await Promise.allSettled([
          runsAPI.compare(
            {
              run_ids: selectedRunIds,
              alignment: mode,
              ...comparisonContext,
            },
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
          if (!controller.signal.aborted) {
            setAvailableMetrics([]);
          }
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
        setAlignmentFallbackNotice(RELATIVE_ALIGNMENT_FALLBACK_NOTICE);
        setAlignmentModeRef.current('relative');
      }

      setAvailableMetrics(result.available);
      setComparison(result.comparison);
    } catch (err) {
      if (controller.signal.aborted) return;
      logError(err, { context: 'ComparisonView.loadComparison' });
      setComparison(null);
      setAlignmentFallbackNotice(null);
      setComparisonError(formatComparisonError(err));
    } finally {
      if (comparisonRequestControllerRef.current === controller) {
        comparisonRequestControllerRef.current = null;
        if (!controller.signal.aborted) setComparisonLoading(false);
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
  const comparisonFetchedOnceRef = useRef(false);
  useEffect(() => {
    const abortInFlight = () => comparisonRequestControllerRef.current?.abort();
    if (!comparisonFetchedOnceRef.current) {
      comparisonFetchedOnceRef.current = true;
      void loadComparison();
      return abortInFlight;
    }
    const timer = setTimeout(() => void loadComparison(), COMPARISON_FETCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      abortInFlight();
    };
  }, [loadComparison]);

  // One assignment for the whole surface: the overlay, the small multiples, the
  // legend and the table all colour a run through this map.
  const runSlots = useRunColorSlots(selectedRunIds);
  const chartTheme = useChartTheme();

  const runLookup = useMemo(() => {
    const lookup = new Map<string, { id: string; name: string }>();
    for (const run of comparison?.runs ?? []) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    for (const run of runCache.values()) {
      lookup.set(String(run.id), { id: String(run.id), name: run.name });
    }
    return lookup;
  }, [comparison, runCache]);
  const selectedRuns = selectedRunIds.map(
    (runId) => runLookup.get(runId) ?? { id: runId, name: runId }
  );
  const workspaceHasNoRuns =
    !loading && !loadError && runsTotal === 0 && debouncedSearch.trim() === '';
  const runNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const [runId, run] of runLookup) {
      names.set(runId, run.name);
    }
    return names;
  }, [runLookup]);

  const emptyState = useMemo(
    () => (comparison ? comparisonEmptyState(comparison, runNames) : null),
    [comparison, runNames]
  );

  const toggleRun = useCallback(
    (runId: string) => {
      if (selectedRunIds.includes(runId)) {
        removeRun(runId);
        setSelectionNotice(null);
      } else if (selectedRunIds.length >= MAX_COMPARISON_RUNS) {
        setSelectionNotice(`Comparisons are limited to ${MAX_COMPARISON_RUNS} runs.`);
      } else {
        addRun(runId);
        setSelectionNotice(null);
      }
    },
    [selectedRunIds, addRun, removeRun]
  );

  const clearMetrics = useCallback(() => {
    updateParams({ selectedMetrics: [] });
  }, [updateParams]);

  return (
    <div className="px-4 py-4 lg:px-6 2xl:px-8">
      <PageHeader
        className="mb-4 border-b pb-4"
        title="Compare Runs"
        actions={
          <>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="view-toggle"
            >
              <Toggle
                pressed={viewMode === 'overlay'}
                onPressedChange={() => setViewMode('overlay')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Overlay view"
              >
                <IconChartLine className="mr-1 h-4 w-4" />
                Overlay
              </Toggle>
              <Toggle
                pressed={viewMode === 'grid'}
                onPressedChange={() => setViewMode('grid')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Grid view"
              >
                <IconLayoutGrid className="mr-1 h-4 w-4" />
                Grid
              </Toggle>
            </div>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="alignment-toggle"
            >
              <Toggle
                pressed={alignmentMode === 'absolute'}
                onPressedChange={() => setAlignmentMode('absolute')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Absolute time"
              >
                <IconClock className="mr-1 h-4 w-4" />
                Absolute
              </Toggle>
              <Toggle
                pressed={alignmentMode === 'relative'}
                onPressedChange={() => setAlignmentMode('relative')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Relative time"
              >
                <IconArrowsJoin className="mr-1 h-4 w-4" />
                Relative
              </Toggle>
            </div>
            <div
              className="flex items-center gap-1 rounded-md border p-0.5"
              data-testid="compatibility-toggle"
            >
              <Toggle
                pressed={compatibilityMode === 'warn'}
                onPressedChange={() => setCompatibilityMode('warn')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Warn compatibility mode"
              >
                Warn
              </Toggle>
              <Toggle
                pressed={compatibilityMode === 'strict'}
                onPressedChange={() => setCompatibilityMode('strict')}
                size="sm"
                className={SEGMENTED_TOGGLE_CLASS}
                aria-label="Strict compatibility mode"
              >
                Strict
              </Toggle>
            </div>
            {/* The comparison already reloads when the selection settles; this is the
                explicit submit for a reader who wants it now, and the one cta the
                screen is allowed. */}
            <Button
              variant="cta"
              onClick={loadComparison}
              disabled={selectedRunIds.length === 0}
              data-testid="run-comparison-button"
            >
              Compare
            </Button>
          </>
        }
      >
        <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-runs-chips">
          {selectedRuns.length === 0 ? (
            <span className="text-sm text-muted-foreground">No runs selected</span>
          ) : (
            selectedRuns.map((run) => (
              <Badge
                key={run.id}
                variant="secondary"
                className="flex max-w-72 items-center gap-1 pr-1"
                data-testid={`selected-run-chip-${run.id}`}
              >
                <span className="truncate">{run.name}</span>
                <button
                  type="button"
                  onClick={() => removeRun(String(run.id))}
                  aria-label={`Remove ${run.name}`}
                  className="ml-1 rounded-sm hover:bg-muted"
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            ))
          )}
        </div>
        {selectedMetrics.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2" data-testid="selected-metrics-chips">
            {selectedMetrics.map((metric) => (
              <Badge key={metric} variant="outline" className="text-xs">
                {metric}
              </Badge>
            ))}
          </div>
        )}
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div
          className={`${selectedRunIds.length > 0 ? 'order-1' : 'order-2'} min-w-0 space-y-4 xl:order-1`}
        >
          <Card className="min-h-[520px]">
            <CardHeader className="border-b pb-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <CardTitle className="text-base">Analysis</CardTitle>
                  {comparison && (
                    <p className="mt-1 text-sm text-muted-foreground">
                      {comparison.runs.length} runs · {comparison.metrics.length} metrics ·{' '}
                      {comparison.alignment.mode} time
                    </p>
                  )}
                </div>
                {selectedRunIds.length > 0 && (
                  <div className="flex items-center gap-2">
                    {comparisonLoading && comparison && (
                      <Badge variant="outline" className="text-xs">
                        Updating
                      </Badge>
                    )}
                    <Button variant="outline" size="sm" onClick={loadComparison}>
                      <IconRefresh className="mr-2 h-4 w-4" />
                      Retry
                    </Button>
                  </div>
                )}
              </div>
            </CardHeader>
            <CardContent className="p-4">
              {selectedRunIds.length === 0 ? (
                <EmptyState
                  className="h-[420px]"
                  icon={IconChartLine}
                  title={workspaceHasNoRuns ? 'Nothing to compare' : 'No runs selected'}
                  description={
                    workspaceHasNoRuns
                      ? 'This workspace has no runs to compare'
                      : 'Select runs from the side rail to begin comparison'
                  }
                />
              ) : comparisonError ? (
                <div className="flex h-[420px] flex-col items-center justify-center gap-3 text-center">
                  <p className="text-sm text-destructive">
                    {withRunNames(comparisonError, runNames)}
                  </p>
                  <Button variant="outline" size="sm" onClick={loadComparison}>
                    Retry
                  </Button>
                </div>
              ) : comparisonLoading && !comparison ? (
                <div className="flex h-[420px] items-center justify-center">
                  <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : comparison ? (
                <div className="space-y-4">
                  {alignmentFallbackNotice && (
                    <Alert
                      variant="info"
                      className="px-3 py-2"
                      data-testid="alignment-fallback-notice"
                    >
                      <AlertDescription className="block">
                        {alignmentFallbackNotice}
                      </AlertDescription>
                    </Alert>
                  )}
                  <ComparisonWarnings comparison={comparison} runNames={runNames} />
                  {emptyState ? (
                    <ComparisonEmptyResult state={emptyState} />
                  ) : (
                    /* Keyed so switching view clears a failure from the other one. */
                    <FeatureErrorBoundary
                      key={viewMode}
                      featureName="The comparison chart"
                      minHeightClassName="min-h-[420px]"
                    >
                      {viewMode === 'grid' ? (
                        <SmallMultiplesGrid comparison={comparison} runSlots={runSlots} />
                      ) : (
                        <ComparisonChart comparison={comparison} runSlots={runSlots} />
                      )}
                    </FeatureErrorBoundary>
                  )}
                </div>
              ) : (
                <div className="flex h-[420px] items-center justify-center text-sm text-muted-foreground">
                  No comparison data returned.
                </div>
              )}
            </CardContent>
          </Card>

          {comparison && (
            <Card>
              <CardHeader className="border-b pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">Series Table</CardTitle>
                  <Badge variant="outline" className="text-xs">
                    {comparison.series.length} series
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="p-0">
                <ComparisonResultsTable
                  comparison={comparison}
                  runNames={runNames}
                  runSlots={runSlots}
                  theme={chartTheme}
                />
                <MissingSeriesSummary comparison={comparison} runNames={runNames} />
              </CardContent>
            </Card>
          )}
        </div>

        <aside
          className={`${selectedRunIds.length > 0 ? 'order-2' : 'order-1'} space-y-4 xl:sticky xl:top-4 xl:order-2 xl:max-h-[calc(100vh-2rem)] xl:overflow-y-auto`}
        >
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-base">Runs</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                placeholder="Search runs..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setRunsOffset(0);
                }}
                data-testid="run-search-input"
              />
              <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                <span>
                  {workspaceHasNoRuns
                    ? 'No runs available'
                    : `${selectedRunIds.length} selected · max ${MAX_COMPARISON_RUNS}`}
                </span>
                <span>{runsTotal} matching runs</span>
              </div>
              {selectionNotice && (
                <output className="block text-xs text-destructive">{selectionNotice}</output>
              )}

              {loadError ? (
                <div className="flex flex-col items-center gap-2 py-4 text-center">
                  <p className="text-sm text-destructive">{loadError}</p>
                  <Button variant="outline" size="sm" onClick={loadRuns}>
                    Retry
                  </Button>
                </div>
              ) : loading ? (
                <div className="flex justify-center py-6">
                  <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                </div>
              ) : (
                <fieldset
                  className="m-0 max-h-72 min-w-0 space-y-0.5 overflow-y-auto border-0 p-0"
                  aria-label="Available runs"
                >
                  {allRuns.length === 0 ? (
                    <p className="py-4 text-center text-sm text-muted-foreground">
                      {search ? 'No runs match your search' : 'No runs available'}
                    </p>
                  ) : (
                    allRuns.map((run) => (
                      <RunSelectorRow
                        key={run.id}
                        run={run}
                        isSelected={selectedRunIds.includes(String(run.id))}
                        onToggle={toggleRun}
                        disabled={
                          !selectedRunIds.includes(String(run.id)) &&
                          selectedRunIds.length >= MAX_COMPARISON_RUNS
                        }
                      />
                    ))
                  )}
                </fieldset>
              )}
              {runsTotal > 0 && (
                <div className="flex items-center justify-between border-t pt-3">
                  <span className="text-xs text-muted-foreground">
                    Page {Math.floor(runsOffset / RUN_SELECTOR_PAGE_SIZE) + 1} of{' '}
                    {Math.ceil(runsTotal / RUN_SELECTOR_PAGE_SIZE)}
                  </span>
                  <div className="flex gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={runsOffset === 0}
                      onClick={() =>
                        setRunsOffset(Math.max(0, runsOffset - RUN_SELECTOR_PAGE_SIZE))
                      }
                    >
                      Previous
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={runsOffset + RUN_SELECTOR_PAGE_SIZE >= runsTotal}
                      onClick={() => setRunsOffset(runsOffset + RUN_SELECTOR_PAGE_SIZE)}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {selectedRunIds.length > 0 && (
            <>
              <Card>
                <CardHeader className="pb-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-base">Metrics</CardTitle>
                    {selectedMetrics.length > 0 && (
                      <Button variant="ghost" size="sm" onClick={clearMetrics}>
                        Show all
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent>
                  {comparisonLoading && availableMetrics.length === 0 ? (
                    <div className="h-10 animate-pulse rounded-md bg-muted" />
                  ) : availableMetrics.length === 0 ? (
                    <p className="text-sm text-muted-foreground">
                      {emptyState?.kind === 'no-data'
                        ? 'These runs hold no measurements, so there are no metrics to pick.'
                        : 'The selected runs returned no numeric metrics.'}
                    </p>
                  ) : (
                    <div className="flex flex-wrap gap-2" data-testid="metric-selector">
                      {availableMetrics.map((metric) => {
                        const selected =
                          selectedMetrics.length === 0 ||
                          selectedMetrics.includes(metric.variable_name);
                        return (
                          <Button
                            key={metric.variable_name}
                            variant={selected ? 'default' : 'outline'}
                            size="sm"
                            onClick={() => toggleMetric(metric.variable_name)}
                            data-testid={`metric-toggle-${metric.variable_name}`}
                          >
                            {metricLabel(metric)}
                          </Button>
                        );
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-base">Context</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-xs text-muted-foreground">
                    All optional. Leave blank to compare every point on run-relative time.
                  </p>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-event-anchor">
                      Event anchor{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-event-anchor"
                      placeholder="e.g. inoculation"
                      value={contextDraft.eventAnchor}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          eventAnchor: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-event-anchor-help"
                      data-testid="event-anchor-input"
                    />
                    <p id="comparison-event-anchor-help" className="text-xs text-muted-foreground">
                      Re-times every run so t=0 is this event.
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-phase-filter">
                      Phase filter{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-phase-filter"
                      placeholder="e.g. production"
                      value={contextDraft.phaseFilter}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          phaseFilter: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-phase-filter-help"
                      data-testid="phase-filter-input"
                    />
                    <p id="comparison-phase-filter-help" className="text-xs text-muted-foreground">
                      Keeps only points inside a named process phase.
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="comparison-requested-unit">
                      Requested unit{' '}
                      <span className="font-normal text-muted-foreground">(optional)</span>
                    </Label>
                    <Input
                      id="comparison-requested-unit"
                      placeholder="e.g. g/L"
                      value={contextDraft.requestedUnit}
                      onChange={(event) =>
                        setContextDraft((draft) => ({
                          ...draft,
                          requestedUnit: event.target.value,
                        }))
                      }
                      aria-describedby="comparison-requested-unit-help"
                      data-testid="requested-unit-input"
                    />
                    <p
                      id="comparison-requested-unit-help"
                      className="text-xs text-muted-foreground"
                    >
                      Converts every series to this unit where the conversion is safe.
                    </p>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
