import { useQuery } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { formatMeasurementBounds } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { FRESHNESS_REASON_LABELS, reasonLabel, scalarDisplay } from '@/lib/results-display';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';

type Value = components['schemas']['QuantityValue'];

function windowLabel(window: Value['window']) {
  if (window.kind === 'all') return 'All readings';
  if (window.kind === 'event') return `Event at ${window.event_hours} h`;
  if (window.kind === 'unresolved') return 'Window unavailable';
  return `${window.start_hours} to ${window.end_hours} h`;
}

export function QuantityResult({ value }: { value: Value }) {
  const { result, spec, unit, interval, window } = value;
  const display = scalarDisplay(result, { symbol: unit, dimensionless: spec.output.dimensionless });
  const method =
    spec.calculation.method === 'rate:v1'
      ? spec.calculation.parameters.fit === 'log_linear'
        ? 'Slope of the natural log over time'
        : 'Slope over time'
      : METHOD_LABELS[spec.calculation.method];
  return (
    <div className="space-y-1 text-sm tabular-nums">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong className="text-base">{display.text}</strong>
        {display.detail && <span>{display.detail}</span>}
        {interval?.interval_low != null && interval.interval_high != null && (
          <span>
            95% CI{' '}
            {formatMeasurementBounds(interval.interval_low, interval.interval_high).join(' to ')}{' '}
            {unit}
          </span>
        )}
      </div>
      <div>
        {method} · {windowLabel(window)} · {result.accounting.included} readings
      </div>
      {result.time_hours != null && <div>Reading at {result.time_hours} h</div>}
      <details className="text-muted-foreground">
        <summary className="cursor-pointer">Reading details</summary>
        <div>Quality · {spec.selection.quality.join(', ')}</div>
        {Object.entries({ ...value.resolver_exclusions, ...result.accounting }).map(
          ([key, count]) =>
            count ? (
              <div key={key}>
                {humanizeCode(key)} · {count}
              </div>
            ) : null
        )}
        {result.origin_ids.map((id) => (
          <div className="break-all" key={id}>
            {id}
          </div>
        ))}
      </details>
    </div>
  );
}

export function RunQuantities({
  runId,
  dataRevision,
  catalogFingerprint,
}: {
  runId: string;
  dataRevision: DataRevision;
  catalogFingerprint: string;
}) {
  const { scopeKey } = useCurrentUser();
  const quantities = useQuery({
    queryKey: runKeys.quantities(scopeKey, runId, dataRevision, catalogFingerprint),
    queryFn: ({ signal }) => runsAPI.quantities(runId, { signal }),
    refetchInterval: (query) =>
      query.state.data?.some((row) => row.state === 'queued' || row.state === 'running')
        ? 2000
        : false,
  });
  if (quantities.isError)
    return <LoadError error={quantities.error} onRetry={() => void quantities.refetch()} />;
  if (quantities.isPending) return <Skeleton className="h-16" />;
  if (!quantities.data.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Run quantities</CardTitle>
      </CardHeader>
      <CardContent>
        <ul className="divide-y">
          {quantities.data.map(({ id, name, published, state, failure }) => (
            <li key={id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <h3 className="font-medium">{name}</h3>
              {state !== 'succeeded' && (
                <div role="status">
                  {humanizeCode(state)} {failure && reasonLabel(failure)}
                </div>
              )}
              {published && (
                <>
                  {!!published.stale_reasons.length && (
                    <div className="text-sm font-medium">
                      Stale ·{' '}
                      {published.stale_reasons
                        .map((reason) => FRESHNESS_REASON_LABELS[reason])
                        .join(', ')}
                    </div>
                  )}
                  <QuantityResult value={published.value} />
                  <time dateTime={published.computed_at} className="text-xs text-muted-foreground">
                    Computed {formatTimestamp(published.computed_at)}
                  </time>
                </>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
