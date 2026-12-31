import type { components } from '@/lib/api/generated/openapi';
import { formatMeasurement, formatMeasurementBounds } from '@/lib/format-measurement';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { scalarDisplay } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';

type Value = components['schemas']['QuantityValue'];

function FitDetails({
  fit,
  unit,
}: {
  fit: NonNullable<Value['result']['fit']>;
  unit: string | null;
}) {
  return (
    <>
      {fit.r_squared != null && <div>R² · {fit.r_squared}</div>}
      {'standard_error' in fit && fit.standard_error != null && (
        <div>Standard error · {formatMeasurement(fit.standard_error, unit ?? '')}</div>
      )}
      {'standard_error_reason' in fit &&
        fit.standard_error_reason === 'autocorrelated_residuals' && (
          <div>95% interval withheld because successive residuals are correlated.</div>
        )}
      {'standard_error_reason' in fit &&
        fit.standard_error_reason === 'insufficient_distinct_times' && (
          <div>95% interval requires readings at three distinct times.</div>
        )}
    </>
  );
}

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
      : spec.calculation.method === 'event_value:v1' &&
          spec.calculation.parameters.selection === 'prior'
        ? 'Last reading at or before the event within ' +
          spec.calculation.parameters.tolerance_hours +
          ' h'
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
        {value.metric} · {method} · {windowLabel(window)} · {result.accounting.included} readings
      </div>
      {value.doubling_time_hours !== null && (
        <div>
          Doubling time of {value.metric} · {formatMeasurement(value.doubling_time_hours, 'h')}
        </div>
      )}
      {spec.calculation.method === 'rate:v1' &&
        spec.calculation.parameters.fit === 'log_linear' && (
          <div className="text-muted-foreground">
            This signal rate excludes dilution and sampling corrections.
          </div>
        )}
      {result.time_hours != null && (
        <div>
          Reading at {result.time_hours} h
          {window.kind === 'event' &&
            result.distance_hours != null &&
            result.distance_hours > 0 &&
            ` · ${result.distance_hours} h from the event`}
        </div>
      )}
      <details className="text-muted-foreground">
        <summary className="cursor-pointer">Reading details</summary>
        {result.fit && <FitDetails fit={result.fit} unit={unit} />}
        <div>
          {value.acquisition?.channel_label ??
            value.acquisition?.instrument_label ??
            value.acquisition?.id}
        </div>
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
