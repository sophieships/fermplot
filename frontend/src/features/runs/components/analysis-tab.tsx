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
  useRunAnalysis,
} from '@/features/runs/hooks/use-run-analysis';
import { DEFAULT_QUALITY_FILTER } from '@/lib/quality';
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

// `value_numeric` is null both for series-only result types and for a scalar the
// calculation could not produce (`_primary_numeric_value`), so the payload decides.
function metricValue(metric: DerivedMetricRead): string {
  if (metric.value_numeric != null) {
    // Number() drops the zeros toPrecision pads: 0.42 stays "0.42".
    return String(Number(metric.value_numeric.toPrecision(4)));
  }
  const series = metric.value_json?.series_outputs;
  if (series !== null && typeof series === 'object' && Object.keys(series).length > 0) {
    return 'series';
  }
  return '--';
}

function unitLabel(metric: DerivedMetricRead): string | null {
  if (metric.value_numeric == null) return null;
  return metric.unit ?? null;
}

// A null payload, an absent key or an explicit null is not a report that nothing was raised.
function metricWarnings(metric: DerivedMetricRead): readonly AnalysisWarning[] | null {
  return metric.value_json?.warnings ?? null;
}

function warningsCell(
  warnings: readonly AnalysisWarning[] | null,
  idPrefix: string
): React.ReactElement {
  if (warnings === null) {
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

// Index keys: warnings carry no id and code+message can be byte-identical (two
// missing_role warnings for `product`). The list is never reordered or filtered here.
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

// `latest_for_run` drops metrics whose computed filter differs from the request, so an
// empty table is not proof that a run has no analysis.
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

export function AnalysisTab({ runId }: AnalysisTabProps): React.ReactElement {
  const [quality, setQuality] = useState<readonly Quality[]>(DEFAULT_QUALITY_FILTER);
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
  // The server's echo once it has answered, so the note describes the rows on screen.
  const requested = requestedQualityFilter ?? quality;
  const otherFilters = computedElsewhere(requested, analysisRuns);

  function toggleQuality(value: Quality, checked: boolean) {
    setQuality((current) => {
      if (checked) {
        return QUALITY_OPTIONS.filter(
          (option) => option.value === value || current.includes(option.value)
        ).map((option) => option.value);
      }
      // The endpoint 422s on an empty filter, so the last selected value cannot be unchecked.
      if (current.length === 1) return current;
      return current.filter((selected) => selected !== value);
    });
  }

  function emptyMetricsMessage(): string {
    if (historyError) {
      return `No derived metrics for quality ${filterLabel(requested)}. The analysis history could not load, so a version computed under another filter may exist.`;
    }
    // A paused (offline) query never answers, so this must not fall through to "no analysis yet".
    if (isHistoryLoading) {
      return `No derived metrics for quality ${filterLabel(requested)}. The analysis history has not loaded yet, so this run may have analysis under another filter.`;
    }
    if (analysisRuns.length === 0) return 'No analysis yet for this run.';
    if (otherFilters.length > 0) {
      return `No derived metrics were computed for quality ${filterLabel(requested)}.`;
    }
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
            {/* title goes on the wrapper span: `disabled:pointer-events-none` suppresses hover on
                the button, so a title or tooltip on the button itself never fires. */}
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
