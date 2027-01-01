import type { components } from '@/lib/api/generated/openapi';
import { balanceRoleLabel } from '@/lib/balance-role-labels';
import { formatMeasurement, formatMeasurementBounds } from '@/lib/format-measurement';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { balanceDisplay, scalarDisplay } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';
import { CalculationDetails } from './calculation-details';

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

function windowLabel(
  window:
    | Value['window']
    | { kind: 'all' }
    | { kind: 'interval'; start_hours: number; end_hours: number }
) {
  if (window.kind === 'all') return 'All readings';
  if (window.kind === 'event') return `Event at ${window.event_hours} h`;
  if (window.kind === 'unresolved') return 'Window unavailable';
  return `${window.start_hours} to ${window.end_hours} h`;
}

export function QuantityResult({
  value,
}: {
  value: components['schemas']['QuantityPreview']['value'];
}) {
  if ('inputs' in value) return <BalanceResult value={value} />;
  return <ScalarResult value={value} />;
}

function ScalarResult({ value }: { value: Value }) {
  const { result, spec, unit, interval, window } = value;
  const display = scalarDisplay(result, {
    symbol: unit === '1' ? null : unit,
    dimensionless: spec.output.dimensionless,
  });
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
        {display.detail && display.detail !== 'Calculated' && <span>{display.detail}</span>}
        {interval?.interval_low != null && interval.interval_high != null && (
          <span>
            95% CI{' '}
            {formatMeasurementBounds(interval.interval_low, interval.interval_high).join(' to ')}{' '}
            {unit}
          </span>
        )}
      </div>
      <div>
        {value.metric} ·{' '}
        {spec.formula &&
        ![
          'sum:v1',
          'difference:v1',
          'scale:v1',
          'ratio:v1',
          'series_ratio:v1',
          'series_difference:v1',
          'linear:v1',
        ].includes(spec.formula.operation)
          ? 'Calculated'
          : method}{' '}
        · {windowLabel(window)} · {result.accounting.included} readings reviewed
        {result.accounting.missing_value > 0 && ` · ${result.accounting.missing_value} skipped`}
      </div>
      {spec.formula?.right && (
        <div>
          {spec.formula.right.name} ·{' '}
          {spec.formula.operation === 'change_difference:v1'
            ? 'Change'
            : spec.formula.operation.startsWith('series_') ||
                spec.formula.operation === 'viable_area:v1'
              ? 'Paired readings'
              : METHOD_LABELS[spec.formula.right.method]}{' '}
          · {windowLabel(spec.formula.right.window)}
        </div>
      )}
      <CalculationDetails evidence={result.calculated} />
      {!!value.resolver_exclusions.import_gap && (
        <div>An unreadable time may fall in this window.</div>
      )}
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

type Balance = components['schemas']['BalanceValue'];

function balanceMethod(value: Balance) {
  const calc = value.spec.calculation;
  switch (calc.method) {
    case 'growth_rate_on_amounts:v1':
      return 'Log-linear biomass growth corrected for volume and sampling';
    case 'yield:v1':
      return 'Net amount formed divided by substrate consumed';
    case 'net_formation:v1':
      return 'Change in vessel amount minus feed plus withdrawals';
    case 'volumetric_productivity:v1': {
      const matrix = calc.product_matrix === 'supernatant' ? 'Supernatant' : 'Broth';
      const method = {
        culture_average: 'Net product formed per liter-hour of culture',
        final_pre_harvest: 'Product formed per final liter per hour to harvest',
        whole_cycle: `Product formed per final liter per cycle hour, including ${calc.parameters.turnaround_hours} h turnaround`,
        production_phase: 'Product formed per final liter per hour of the production phase',
      }[calc.parameters.variant];
      return `${matrix} · ${method}`;
    }
    case 'specific_rate:v1':
      return 'Slope of net ' + calc.parameters.direction + ' against cumulative biomass exposure';
    case 'mean_specific_rate:v1':
      return 'Net ' + calc.parameters.direction + ' divided by cumulative biomass exposure';
    case 'closure:v1':
    case 'mass_closure:v1':
    case 'viable_cell_integrals:v1':
      return METHOD_LABELS[calc.method];
  }
}

function BalanceResult({ value }: { value: Balance }) {
  const { result, interval, inputs } = value;
  const display = balanceDisplay(result);
  const skipped = Object.values(result.accounting).reduce(
    (sum, item) => sum + item.missing_value,
    0
  );
  const usesWithdrawals = result.method !== 'viable_cell_integrals:v1';
  const counters =
    result.method === 'yield:v1'
      ? [
          ['formed_concentration', 'formed_delivered'],
          ['consumed_concentration', 'consumed_delivered'],
        ]
      : result.method === 'growth_rate_on_amounts:v1'
        ? []
        : [['concentration' in inputs ? 'concentration' : 'species', 'delivered']];
  const withoutCounters = counters.flatMap(([source, counter]) =>
    inputs[source] && !inputs[counter] ? [inputs[source].metric] : []
  );
  const start = result.actual_start_hours ?? result.fit?.actual_start_hours;
  const end = result.actual_end_hours ?? result.fit?.actual_end_hours;
  return (
    <div className="space-y-1 text-sm tabular-nums">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <strong className="text-base">{display.text}</strong>
        {display.detail && <span>{display.detail}</span>}
        {interval?.interval_low != null && interval.interval_high != null && (
          <span>
            95% CI{' '}
            {formatMeasurementBounds(interval.interval_low, interval.interval_high).join(' to ')}{' '}
            {result.basis ?? result.unit}
          </span>
        )}
      </div>
      <div>
        {balanceMethod(value)} · Analysis convention v{value.convention_version}
        {skipped > 0 && ` · ${skipped} skipped`}
      </div>
      {Object.values(inputs).some((input) => input.resolver_exclusions.import_gap) && (
        <div>An unreadable time may fall in this window.</div>
      )}
      {withoutCounters.length > 0 && (
        <div>
          No delivery counter for {withoutCounters.join(', ')}. Only recorded feeds and additions
          count.
        </div>
      )}
      {usesWithdrawals && result.withdrawal_source === 'samples' && (
        <div>Withdrawals use run samples only.</div>
      )}
      {start != null && end != null && (
        <div>
          {start} to {end} h
        </div>
      )}
      {value.doubling_time_hours !== null && (
        <div>Biomass doubling time · {formatMeasurement(value.doubling_time_hours, 'h')}</div>
      )}
      {result.volume_warning && <div>{humanizeCode(result.volume_warning)}</div>}
      <details className="text-muted-foreground">
        <summary className="cursor-pointer">Reading details</summary>
        {result.fit && <FitDetails fit={result.fit} unit={result.basis ?? result.unit} />}
        <div>Maximum gap · {value.spec.calculation.parameters.max_bracket_gap_hours} h</div>
        <div>Quality · {value.spec.selection.quality.join(', ')}</div>
        {result.volume_source && <div>Volume · {humanizeCode(result.volume_source)}</div>}
        {usesWithdrawals && result.withdrawal_source && (
          <div>Withdrawals · {humanizeCode(result.withdrawal_source)}</div>
        )}
        {Object.entries(inputs).map(([role, input]) => (
          <div key={role} className="mt-1">
            {balanceRoleLabel(role)} · {input.metric}
            {result.method !== 'net_formation:v1' && ` · ${windowLabel(input.window)}`}
            <div>
              {input.acquisition?.channel_label ??
                input.acquisition?.instrument_label ??
                input.acquisition?.id}
            </div>
            {Object.entries({ ...input.resolver_exclusions, ...result.accounting[role] }).map(
              ([key, n]) =>
                n ? (
                  <span className="me-3" key={key}>
                    {humanizeCode(key)} {n}
                  </span>
                ) : null
            )}
          </div>
        ))}
      </details>
    </div>
  );
}
