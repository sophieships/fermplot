import { useState } from 'react';
import { LoadError } from '@/components/load-error';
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
import type { GrowthSuggestion } from '@/lib/api/endpoints/runs';
import { acquisitionTitleSuffixes } from '@/lib/series-identity';
import { formatUnitSymbol } from '@/lib/units';
import type { DataRevision } from '@/lib/validation/common.schema';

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
    return <p className="text-sm text-muted-foreground">{suggestion.message}</p>;
  }
  if (suggestion.outcome === 'metric_choice_required') {
    return (
      <div className="space-y-1">
        <p className="text-sm text-muted-foreground">More than one biomass metric</p>
        <ul className="text-sm" aria-label="Biomass candidates">
          {suggestion.candidates.map(({ metric }) => (
            <li key={metric.id}>{metric.name}</li>
          ))}
        </ul>
      </div>
    );
  }
  if (suggestion.outcome === 'series_choice_required') {
    const series = suggestion.candidates.flatMap((candidate) =>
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
  const rateLabel = rate.value === null ? 'Log-linear rate' : 'Exploratory log-linear rate';
  return (
    <div className="space-y-2">
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4" data-testid="growth-suggestion-result">
        <Fact term="Series">{seriesLabel(suggestion)}</Fact>
        <Fact term="Window">
          {rounded(window.start_hours)} to {rounded(window.end_hours)} h
        </Fact>
        <Fact term={`${rateLabel} of ${name}`}>
          {rate.value === null
            ? `No rate: ${rate.reason ?? rate.outcome}`
            : `${rounded(rate.value)} 1/h`}
        </Fact>
        <Fact term={`Doubling time of ${name}`}>
          {rate.doubling_time_hours === null ? '--' : `${rounded(rate.doubling_time_hours)} h`}
        </Fact>
        <Fact term="R²">{rate.r_squared === null ? '--' : rounded(rate.r_squared)}</Fact>
        <Fact term="Standard error">
          {rate.standard_error === null ? '--' : `${rounded(rate.standard_error)} 1/h`}
        </Fact>
        <Fact term="n">{rate.n}</Fact>
      </dl>
      {window.starts_at_first_reading && (
        <p className="text-sm text-muted-foreground">
          Window starts at the first reading and may include lag.
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Feed dilution makes a concentration rate read low, and evaporation makes it read high.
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
  const initial = useGrowthSuggestion(runId, dataRevision, catalogFingerprint, {
    metricId: null,
    includeSuspect: false,
  });
  const suggestion = useGrowthSuggestion(runId, dataRevision, catalogFingerprint, {
    metricId,
    includeSuspect,
  });
  const answered = suggestion.data;
  const options = answered?.available_metrics ?? initial.data?.available_metrics ?? [];

  let body: React.ReactNode;
  if (suggestion.isError) {
    body = <LoadError error={suggestion.error} onRetry={() => void suggestion.refetch()} />;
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
              {options.map(({ id, name }) => (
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
