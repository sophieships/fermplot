'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { useGrowthSuggestion } from '@/features/runs/hooks/use-growth-suggestion';
import { useRunData } from '@/features/runs/hooks/use-run-data';
import { getApiErrorMessage } from '@/lib/error-utils';
import { acquisitionTitleSuffixes } from '@/lib/series-identity';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { GrowthSuggestion } from '@/lib/api/endpoints/runs';

function rounded(value: number): string {
  // Number() drops the zeros toPrecision pads: 0.42 stays "0.42".
  return String(Number(value.toPrecision(4)));
}

function seriesLabel(suggestion: GrowthSuggestion): string {
  const unit = formatUnitSymbol(suggestion.unit);
  const name = suggestion.metric?.name ?? '';
  return unit ? `${name} (${unit})` : name;
}

function Fact({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm font-medium tabular-nums">{children}</dd>
    </div>
  );
}

function Outcome({ suggestion }: { suggestion: GrowthSuggestion }): React.ReactElement | null {
  if (suggestion.outcome === 'no_biomass_metric') {
    return <p className="text-sm text-muted-foreground">No biomass metric on this run</p>;
  }
  if (suggestion.outcome === 'metric_choice_required') {
    return <p className="text-sm text-muted-foreground">More than one biomass metric</p>;
  }
  if (suggestion.outcome === 'series_choice_required') {
    const series = (suggestion.candidates ?? []).flatMap((candidate) =>
      candidate.acquisition ? [{ acquisition: candidate.acquisition, unit: candidate.unit }] : []
    );
    const suffixes = acquisitionTitleSuffixes(series.map(({ acquisition }) => acquisition));
    return (
      <div className="space-y-1">
        <p className="text-sm text-muted-foreground">
          More than one series of {seriesLabel(suggestion)}
        </p>
        <ul className="text-sm" data-testid="growth-suggestion-series">
          {series.map(({ acquisition, unit }, index) => {
            const symbol = formatUnitSymbol(unit);
            return (
              <li key={`${acquisition.id}:${unit ?? ''}`} title={acquisition.id}>
                {symbol ? `${suffixes[index]} (${symbol})` : suffixes[index]}
              </li>
            );
          })}
        </ul>
      </div>
    );
  }
  if (suggestion.outcome === 'log_unit_incompatible') {
    return (
      <p className="text-sm">
        No log-linear rate of {seriesLabel(suggestion)}: its unit has an offset
      </p>
    );
  }
  if (suggestion.outcome === 'search_budget_exceeded') {
    return <p className="text-sm">Series too long and noisy to search for a window</p>;
  }
  if (suggestion.outcome === 'no_window' || !suggestion.window || !suggestion.rate) {
    return <p className="text-sm">No exponential window found</p>;
  }
  const { window, rate } = suggestion;
  const name = suggestion.metric?.name ?? '';
  return (
    <div className="space-y-2">
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3" data-testid="growth-suggestion-result">
        <Fact term="Series">{seriesLabel(suggestion)}</Fact>
        <Fact term="Window">
          {rounded(window.start_hours)} to {rounded(window.end_hours)} h
        </Fact>
        <Fact term={`Log-linear rate of ${name}`}>
          {rate.value === null
            ? `No rate: ${rate.reason ?? rate.outcome}`
            : `${rounded(rate.value)} 1/h`}
        </Fact>
        <Fact term={`Doubling time of ${name}`}>
          {rate.doubling_time_hours === null ? '--' : `${rounded(rate.doubling_time_hours)} h`}
        </Fact>
        <Fact term="R²">{rate.r_squared === null ? '--' : rounded(rate.r_squared)}</Fact>
        <Fact term="n">{rate.n}</Fact>
      </dl>
      <p className="text-sm text-muted-foreground">
        A concentration rate excludes dilution by feed.
      </p>
    </div>
  );
}

interface GrowthSuggestionCardProps {
  runId: string;
  dataRevision: DataRevision;
  catalogFingerprint: string;
}

export function GrowthSuggestionCard({
  runId,
  dataRevision,
  catalogFingerprint,
}: GrowthSuggestionCardProps): React.ReactElement {
  const [metricId, setMetricId] = useState<string | null>(null);
  const [includeSuspect, setIncludeSuspect] = useState(false);
  const suggestion = useGrowthSuggestion(runId, dataRevision, { metricId, includeSuspect });
  const { availableVariables } = useRunData(runId, dataRevision, { catalog: catalogFingerprint });

  const answered = suggestion.data;
  const metrics = new Map<string, string>();
  for (const metric of [
    ...(answered?.metric ? [answered.metric] : []),
    ...(answered?.candidates ?? []).map((candidate) => candidate.metric),
  ]) {
    metrics.set(metric.id, metric.name);
  }
  for (const variable of availableVariables) {
    const id = variable.descriptor.metric_id;
    if (!metrics.has(id)) {
      metrics.set(id, metricNameWithoutUnit(variable.variable_display_name, variable.unit ?? null));
    }
  }
  const options = [...metrics].sort(([, left], [, right]) => left.localeCompare(right));

  let body: React.ReactNode;
  if (suggestion.isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm text-destructive">{getApiErrorMessage(suggestion.error)}</p>
        <Button variant="outline" size="sm" onClick={() => void suggestion.refetch()}>
          Try again
        </Button>
      </div>
    );
  } else if (suggestion.isPending) {
    body = <Skeleton className="h-16 w-full" />;
  } else {
    body = <Outcome suggestion={suggestion.data} />;
  }

  return (
    <Card data-testid="growth-suggestion-card">
      <CardHeader>
        <CardTitle>Suggested growth window</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-4">
          <Select value={metricId ?? answered?.metric?.id ?? ''} onValueChange={setMetricId}>
            <SelectTrigger size="sm" aria-label="Metric">
              <SelectValue placeholder="Choose a metric" />
            </SelectTrigger>
            <SelectContent>
              {options.map(([id, name]) => (
                <SelectItem key={id} value={id}>
                  {name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <div className="flex items-center gap-2">
            <Checkbox
              id="growth-suggestion-suspect"
              checked={includeSuspect}
              onCheckedChange={(checked) => setIncludeSuspect(checked === true)}
            />
            <Label htmlFor="growth-suggestion-suspect">Include suspect points</Label>
          </div>
        </div>
        <p className="text-sm text-muted-foreground">
          Suggested from the data. Not declared and not saved.
        </p>
        {body}
      </CardContent>
    </Card>
  );
}
