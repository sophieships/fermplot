'use client';

import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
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
import {
  ANALYSIS_READ_DENIED,
  ANALYSIS_WRITE_DENIED,
  analysisErrorMessage,
  DEFAULT_ANALYSIS_QUALITY,
  useRunAnalysis,
} from '@/features/runs/hooks/use-run-analysis';
import type { AnalysisWarning, DerivedMetricRead } from '@/lib/validation/analysis.schema';
import type { Quality } from '@/lib/validation/common.schema';

const QUALITY_OPTIONS: readonly { value: Quality; label: string }[] = [
  { value: 'good', label: 'Good' },
  { value: 'suspect', label: 'Suspect' },
  { value: 'bad', label: 'Bad' },
];

const STALE_EXPLANATION = 'curation changed since this was computed';

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleString();
}

function filterLabel(qualities: readonly Quality[]): string {
  return qualities.join(', ');
}

/**
 * The scalar value, `series` for a result type that materializes no scalar, or `--`.
 *
 * `value_numeric` is null both for series-only result types (`peaks`) and for a scalar the
 * calculation could not produce (`backend/app/services/derived_metrics.py`,
 * `_primary_numeric_value`), so the payload decides which of the two this row is rather than
 * the null alone.
 */
function metricValue(metric: DerivedMetricRead): string {
  if (metric.value_numeric != null) {
    // toPrecision then back through Number drops the zeros it pads, so 0.42 stays "0.42"
    // while 0.4166666 becomes "0.4167".
    return String(Number(metric.value_numeric.toPrecision(4)));
  }
  const series = metric.value_json?.series_outputs;
  if (series !== null && typeof series === 'object' && Object.keys(series).length > 0) {
    return 'series';
  }
  return '--';
}

/**
 * The unit to print beside a row's value, or null when none belongs there.
 *
 * The label is whatever `value_unit` composed server-side for the metric itself; it is never
 * inferred here from the source variable, because a growth rate off a `g/L` biomass series is
 * `1/h`. The value check repeats a guarantee the API already makes: a response is external
 * data, and a unit printed beside `series` or `--` would describe nothing.
 */
function unitLabel(metric: DerivedMetricRead): string | null {
  if (metric.value_numeric == null) return null;
  return metric.unit ?? null;
}

/**
 * The diagnostics this metric's own computation recorded, or null if none reached the client.
 *
 * They ride inside `value_json` rather than in a field of their own
 * (`backend/app/services/derived_metrics.py`, `_result_payload`), and are the row-level
 * counterpart of the warnings the analysis-run history lists. `_result_payload` has written
 * the key since derived metrics existed, but a null payload, an absent key and an explicit
 * null are all shapes the column and the schema still permit, and none of them is a report
 * that the computation raised nothing. This is the external-data guard `unitLabel` also
 * applies: what the client cannot vouch for reads "nobody looked", not "nothing was found".
 */
function metricWarnings(metric: DerivedMetricRead): readonly AnalysisWarning[] | null {
  return metric.value_json?.warnings ?? null;
}

/** The warnings cell: a disclosure, `None` for a clean row, `--` when none were recorded. */
function warningsCell(
  warnings: readonly AnalysisWarning[] | null,
  idPrefix: string
): React.ReactElement {
  if (warnings === null) {
    // `--` is the table's "cannot say" everywhere else too, so the title says which one this
    // is — the same way the stale badge carries its reason.
    return (
      <span
        className="text-muted-foreground"
        title="This row's diagnostics did not reach the client"
      >
        --
      </span>
    );
  }
  if (warnings.length === 0) return <span className="text-muted-foreground">None</span>;
  return <WarningDisclosure warnings={warnings} idPrefix={idPrefix} />;
}

/**
 * A warning count that expands its text in place, for a metric row and for the run history.
 *
 * Index keys: warnings carry no id, and code+message does not identify one either — on the
 * run-history side YieldMethod and ProductivityMethod both report on the `product` role, so a
 * run with no product-role variable holds two byte-identical missing_role warnings. Either
 * list is an immutable server snapshot that is never reordered or filtered here, so the index
 * is stable for as long as its row exists.
 */
function WarningDisclosure({
  warnings,
  idPrefix,
}: {
  warnings: readonly AnalysisWarning[];
  idPrefix: string;
}): React.ReactElement {
  return (
    <Collapsible>
      <CollapsibleTrigger className="text-sm underline underline-offset-4">
        {warnings.length} {warnings.length === 1 ? 'warning' : 'warnings'}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul className="mt-1 space-y-1 text-sm text-muted-foreground">
          {warnings.map((warning, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: nothing else identifies a warning; see WarningDisclosure's docstring
            <li key={`${idPrefix}-${index}`}>
              <span className="font-mono text-xs">{warning.code}</span> {warning.message}
            </li>
          ))}
        </ul>
      </CollapsibleContent>
    </Collapsible>
  );
}

/**
 * Analysis-run quality filters that differ from the requested one.
 *
 * `latest_for_run` (`backend/app/services/derived_metrics.py`) drops every metric whose
 * computed filter differs from the request, so an empty table is not proof that a run has no
 * analysis — for a dropped row the run history is the only surviving record of the filter it
 * was computed under.
 */
function computedElsewhere(
  requested: readonly Quality[],
  analysisRuns: readonly { quality_filter?: readonly Quality[] | null }[]
): string[] {
  const requestedLabel = filterLabel(requested);
  const labels = new Set<string>();
  for (const analysisRun of analysisRuns) {
    const computed = analysisRun.quality_filter;
    if (!computed || computed.length === 0) continue;
    const label = filterLabel(computed);
    if (label !== requestedLabel) labels.add(label);
  }
  return [...labels];
}

interface AnalysisTabProps {
  runId: string;
}

/** Derived metrics, their freshness, and the analysis runs that produced them, for one run. */
export function AnalysisTab({ runId }: AnalysisTabProps): React.ReactElement {
  const [quality, setQuality] = useState<readonly Quality[]>(DEFAULT_ANALYSIS_QUALITY);
  const {
    metrics,
    requestedQualityFilter,
    analysisRuns,
    historyHasMore,
    historyTotal,
    historyLimit,
    isMetricsLoading,
    metricsError,
    isHistoryLoading,
    historyError,
    refetch,
    canRunAnalysis,
    runAnalysis,
    recompute,
  } = useRunAnalysis(runId, quality);

  const isWriting = runAnalysis.isPending || recompute.isPending;
  const writeBlockedReason = canRunAnalysis ? undefined : ANALYSIS_WRITE_DENIED;
  // The server's own echo once it has answered, so the note describes the rows on screen
  // rather than a selection the request has not reached yet.
  const requested = requestedQualityFilter ?? quality;
  const otherFilters = computedElsewhere(requested, analysisRuns);

  function toggleQuality(value: Quality, checked: boolean) {
    setQuality((current) => {
      if (checked) {
        return QUALITY_OPTIONS.filter(
          (option) => option.value === value || current.includes(option.value)
        ).map((option) => option.value);
      }
      // The endpoint rejects an empty filter (422), so the last selected value stays checked
      // and its checkbox is disabled to say so.
      if (current.length === 1) return current;
      return current.filter((selected) => selected !== value);
    });
  }

  /** Why the table is empty — never "no analysis" unless the history establishes it. */
  function emptyMetricsMessage(): string {
    if (historyError) {
      return `No derived metrics for quality ${filterLabel(requested)}. The analysis history could not load, so a version computed under another filter may exist.`;
    }
    // Before the history answers nothing is established, and a paused query (offline) never
    // answers at all — so this must not fall through to "no analysis yet", and the copy must not
    // promise a check that may never finish.
    if (isHistoryLoading) {
      return `No derived metrics for quality ${filterLabel(requested)}. The analysis history has not loaded yet, so this run may have analysis under another filter.`;
    }
    if (analysisRuns.length === 0) return 'No analysis yet for this run.';
    if (otherFilters.length > 0) {
      return `No derived metrics were computed for quality ${filterLabel(requested)}.`;
    }
    // The run has analysis runs and none of them names a different filter, so the missing piece
    // is materialization: POST /analysis-runs records results without writing metric versions.
    // Hedged when older runs sit outside the window, since one of those may name another filter.
    const window = historyHasMore ? ` Only the ${historyLimit} most recent runs were checked.` : '';
    return `This run has analysis runs but no materialized metrics for quality ${filterLabel(requested)}. Recompute writes them.${window}`;
  }

  function errorBody(what: string, error: unknown): React.ReactElement {
    return (
      <div className="space-y-3">
        <p className="text-sm font-medium">{what} could not load.</p>
        <p className="text-sm text-muted-foreground">
          {analysisErrorMessage(error, ANALYSIS_READ_DENIED)}
        </p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
  }

  let metricsBody: React.ReactNode;
  if (metricsError) {
    metricsBody = errorBody('Derived metrics', metricsError);
  } else if (isMetricsLoading) {
    metricsBody = (
      <div className="space-y-3">
        {['first', 'second', 'third'].map((row) => (
          <Skeleton key={row} className="h-9 w-full" />
        ))}
      </div>
    );
  } else if (metrics.length === 0) {
    metricsBody = (
      <p className="text-sm text-muted-foreground" data-testid="analysis-metrics-empty">
        {emptyMetricsMessage()}
      </p>
    );
  } else {
    metricsBody = (
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Result type</TableHead>
              <TableHead>Variable</TableHead>
              <TableHead>Value</TableHead>
              <TableHead className="text-right">Version</TableHead>
              <TableHead>Method</TableHead>
              <TableHead>State</TableHead>
              <TableHead>Warnings</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {metrics.map((metric) => {
              const unit = unitLabel(metric);
              const warnings = metricWarnings(metric);
              return (
                <TableRow key={metric.id} data-testid={`analysis-metric-${metric.id}`}>
                  <TableCell className="font-medium">{metric.result_type}</TableCell>
                  <TableCell>
                    {metric.variable_display_name ?? metric.variable_code ?? '--'}
                  </TableCell>
                  <TableCell>
                    {metricValue(metric)}
                    {unit && <span className="ml-1 text-muted-foreground">{unit}</span>}
                  </TableCell>
                  <TableCell className="text-right">{metric.version}</TableCell>
                  <TableCell className="text-muted-foreground">{metric.method_version}</TableCell>
                  <TableCell>
                    {metric.stale ? (
                      <Badge variant="outline" title={STALE_EXPLANATION}>
                        Stale
                      </Badge>
                    ) : (
                      <span className="text-muted-foreground">Current</span>
                    )}
                  </TableCell>
                  <TableCell>{warningsCell(warnings, metric.id)}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    );
  }

  let historyBody: React.ReactNode;
  if (historyError) {
    // Its own branch, not the empty state: "No analysis yet for this run" for a request that
    // failed would state a fact about the run's data that nobody has established.
    historyBody = errorBody('Analysis runs', historyError);
  } else if (isHistoryLoading) {
    historyBody = <Skeleton className="h-9 w-full" />;
  } else if (analysisRuns.length === 0) {
    historyBody = <p className="text-sm text-muted-foreground">No analysis runs recorded yet.</p>;
  } else {
    historyBody = (
      <ul className="divide-y" data-testid="analysis-run-history">
        {historyHasMore && (
          <li className="pb-3 text-sm text-muted-foreground">
            Showing the {historyLimit} most recent of {historyTotal}.
          </li>
        )}
        {analysisRuns.map((analysisRun) => {
          const warnings = analysisRun.warnings ?? [];
          return (
            <li key={analysisRun.id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <span className="font-medium">{analysisRun.analysis_type}</span>
                <Badge variant="outline">{analysisRun.status}</Badge>
                <span className="text-muted-foreground">
                  {formatTimestamp(analysisRun.created_at)}
                </span>
                {analysisRun.quality_filter && analysisRun.quality_filter.length > 0 && (
                  <span className="text-muted-foreground">
                    quality {filterLabel(analysisRun.quality_filter)}
                  </span>
                )}
              </div>
              {warnings.length > 0 && (
                <WarningDisclosure warnings={warnings} idPrefix={analysisRun.id} />
              )}
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <div className="space-y-6" data-testid="run-analysis-tab">
      <Card>
        <CardHeader>
          <CardTitle>Derived metrics</CardTitle>
          <CardDescription>
            The latest version of each metric materialized for this run, and whether curation has
            moved since.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <fieldset
              className="flex flex-wrap items-center gap-4"
              aria-label="Measurement quality"
            >
              <span className="text-sm text-muted-foreground">Quality</span>
              {QUALITY_OPTIONS.map((option) => {
                const checked = quality.includes(option.value);
                const isLastSelected = checked && quality.length === 1;
                return (
                  <div key={option.value} className="flex items-center gap-2">
                    <Checkbox
                      id={`analysis-quality-${option.value}`}
                      checked={checked}
                      disabled={isLastSelected}
                      title={
                        isLastSelected ? 'Analysis needs at least one quality value.' : undefined
                      }
                      onCheckedChange={(next) => toggleQuality(option.value, next === true)}
                    />
                    <Label htmlFor={`analysis-quality-${option.value}`}>{option.label}</Label>
                  </div>
                );
              })}
            </fieldset>
            {/* The reason rides on wrappers, not on the buttons: `disabled:pointer-events-none`
                suppresses hover on the control itself, so neither a Radix tooltip trigger nor a
                native title on the button would ever fire. The paragraph below states the same
                reason without needing a hover at all. */}
            <div className="flex flex-wrap items-center gap-2">
              <span title={writeBlockedReason}>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!canRunAnalysis || isWriting}
                  onClick={() => runAnalysis.mutate()}
                >
                  Run analysis
                </Button>
              </span>
              <span title={writeBlockedReason}>
                <Button
                  size="sm"
                  disabled={!canRunAnalysis || isWriting}
                  onClick={() => recompute.mutate()}
                >
                  Recompute
                </Button>
              </span>
            </div>
          </div>
          {!canRunAnalysis && (
            <p className="text-sm text-muted-foreground">{ANALYSIS_WRITE_DENIED}</p>
          )}
          {/* Recompute is the write that fills this table: `materialize_analysis_run` has one
              production caller, `recompute_run` (`backend/app/services/derived_metrics.py`),
              while POST /analysis-runs records analysis results alone. */}
          <p className="text-sm text-muted-foreground">
            Requested quality: {filterLabel(requested)}. Recompute materializes a new version of
            every metric for this filter.
          </p>
          {otherFilters.length > 0 && (
            <p className="text-sm text-muted-foreground" data-testid="analysis-filter-mismatch">
              This run also has an analysis run recorded over {otherFilters.join('; ')} — recompute
              under that filter to materialize its metrics.
            </p>
          )}
          {metricsBody}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Analysis runs</CardTitle>
          <CardDescription>
            The most recent analysis executions recorded for this run, newest first.
          </CardDescription>
        </CardHeader>
        <CardContent>{historyBody}</CardContent>
      </Card>
    </div>
  );
}
