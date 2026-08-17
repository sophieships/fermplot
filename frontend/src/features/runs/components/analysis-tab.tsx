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
import { DEFAULT_ANALYSIS_QUALITY, useRunAnalysis } from '@/features/runs/hooks/use-run-analysis';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { DerivedMetricRead } from '@/lib/validation/analysis.schema';
import type { Quality } from '@/lib/validation/common.schema';

const QUALITY_OPTIONS: readonly { value: Quality; label: string }[] = [
  { value: 'good', label: 'Good' },
  { value: 'suspect', label: 'Suspect' },
  { value: 'bad', label: 'Bad' },
];

const SCIENTIST_ONLY = 'Running analysis needs the scientist role in this workspace.';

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
 * calculation could not produce (`_primary_numeric_value`,
 * `backend/app/services/derived_metrics.py:406-415`), so the payload decides which of the two
 * this row is rather than the null alone.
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
 * Analysis-run quality filters that differ from the requested one.
 *
 * `latest_for_run` drops every metric whose computed filter differs from the request, so an
 * empty table is not proof that a run has no analysis — the run history is where the filter
 * it *was* computed under survives.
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
    isLoading,
    isError,
    error,
    refetch,
    canRunAnalysis,
    runAnalysis,
    recompute,
  } = useRunAnalysis(runId, quality);

  const isWriting = runAnalysis.isPending || recompute.isPending;
  const writeBlockedReason = canRunAnalysis ? undefined : SCIENTIST_ONLY;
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

  let metricsBody: React.ReactNode;
  if (isError) {
    metricsBody = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Analysis could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={refetch}>
          Try again
        </Button>
      </div>
    );
  } else if (isLoading) {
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
        {analysisRuns.length === 0
          ? 'No analysis yet for this run.'
          : `No derived metrics were computed for quality ${filterLabel(requested)}.`}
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
            </TableRow>
          </TableHeader>
          <TableBody>
            {metrics.map((metric) => (
              <TableRow key={metric.id}>
                <TableCell className="font-medium">{metric.result_type}</TableCell>
                <TableCell>
                  {metric.variable_display_name ?? metric.variable_code ?? '--'}
                </TableCell>
                <TableCell>{metricValue(metric)}</TableCell>
                <TableCell className="text-right">{metric.version}</TableCell>
                <TableCell className="text-muted-foreground">{metric.method_version}</TableCell>
                <TableCell>
                  {metric.stale ? (
                    // `title` rather than the Tooltip primitive: the same explanation has to
                    // work on the disabled write buttons below, which swallow the pointer
                    // events a Radix tooltip trigger needs.
                    <Badge variant="outline" title={STALE_EXPLANATION}>
                      Stale
                    </Badge>
                  ) : (
                    <span className="text-muted-foreground">Current</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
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
            <fieldset className="flex flex-wrap items-center gap-4">
              <legend className="sr-only">Measurement quality</legend>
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
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={!canRunAnalysis || isWriting}
                title={writeBlockedReason}
                onClick={() => runAnalysis.mutate()}
              >
                Run analysis
              </Button>
              <Button
                size="sm"
                disabled={!canRunAnalysis || isWriting}
                title={writeBlockedReason}
                onClick={() => recompute.mutate()}
              >
                Recompute
              </Button>
            </div>
          </div>
          {!canRunAnalysis && <p className="text-sm text-muted-foreground">{SCIENTIST_ONLY}</p>}
          {/* Recompute is the write that fills this table: only `recompute_run`
              (`backend/app/services/derived_metrics.py:149-206`) materializes derived metric
              versions, while POST /analysis-runs records analysis results alone. */}
          <p className="text-sm text-muted-foreground">
            Requested quality: {filterLabel(requested)}. Recompute materializes a new version of
            every metric for this filter.
          </p>
          {otherFilters.length > 0 && (
            <p className="text-sm text-muted-foreground" data-testid="analysis-filter-mismatch">
              This run also has analysis computed over {otherFilters.join('; ')} — those versions
              are not shown under the requested {filterLabel(requested)} filter.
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
        <CardContent>
          {isLoading ? (
            <Skeleton className="h-9 w-full" />
          ) : analysisRuns.length === 0 ? (
            <p className="text-sm text-muted-foreground">No analysis yet for this run.</p>
          ) : (
            <ul className="divide-y" data-testid="analysis-run-history">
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
                      <Collapsible>
                        <CollapsibleTrigger className="text-sm underline underline-offset-4">
                          {warnings.length} {warnings.length === 1 ? 'warning' : 'warnings'}
                        </CollapsibleTrigger>
                        <CollapsibleContent>
                          <ul className="mt-1 space-y-1 text-sm text-muted-foreground">
                            {warnings.map((warning) => (
                              // Warnings carry no id. Code plus message identifies one: every
                              // message embeds the role or result type it fired for, so a run
                              // cannot hold two identical warnings.
                              <li key={`${analysisRun.id}-${warning.code}-${warning.message}`}>
                                <span className="font-mono text-xs">{warning.code}</span>{' '}
                                {warning.message}
                              </li>
                            ))}
                          </ul>
                        </CollapsibleContent>
                      </Collapsible>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
