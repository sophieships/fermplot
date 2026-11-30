import type { components } from '@/lib/api/generated/openapi';
import type { RateChoice } from '@/lib/validation/experiment-responses.schema';

type Schemas = components['schemas'];
type Scalar = Pick<Schemas['RetainedScalarResult'], 'accounting' | 'fit' | 'method'>;
type RateInterval = Schemas['RateInterval'];

function slopeUncertainty(fit: Scalar['fit'], interval?: RateInterval | null) {
  if (!fit || !('standard_error' in fit)) return 'Not recorded';
  if (fit.standard_error_reason === 'autocorrelated_residuals')
    return 'Withheld — autocorrelated residuals';
  if (fit.standard_error_reason === 'fit_unavailable') return 'Withheld — fit unavailable';
  if (fit.standard_error_reason !== null) return 'Withheld — reason unavailable';
  if (!interval || interval.interval_low === null || interval.interval_high === null)
    return 'Not recorded';
  const halfWidth = (interval.interval_high - interval.interval_low) / 2;
  return `± ${Number(halfWidth.toPrecision(3))} (95%)`;
}

export function RateEvidence({
  scalar,
  rate,
  units,
  interval,
}: {
  scalar: Scalar;
  rate?: RateChoice | null;
  units: readonly Pick<Schemas['RetainedUnit'], 'id' | 'symbol'>[];
  interval?: RateInterval | null;
}) {
  if (scalar.method !== 'rate:v1') return null;
  const fit = scalar.fit;
  const basis = rate?.approval.input_basis;
  const unitLabel = (id: string) => units.find((unit) => unit.id === id)?.symbol ?? `Unit ${id}`;
  return (
    <section aria-label="Rate evidence" className="space-y-2 text-sm">
      <h4 className="font-medium">Rate evidence</h4>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 break-words">
        <dt>Fit</dt>
        <dd>
          {rate
            ? rate.approval.fit === 'linear'
              ? 'Linear'
              : rate.approval.fit === 'log_linear'
                ? 'Natural-log linear'
                : 'Unknown fit'
            : 'Approval not recorded'}
        </dd>
        <dt>Input basis</dt>
        <dd>
          {basis
            ? basis.dimensionless
              ? 'Dimensionless'
              : unitLabel(basis.unit_id!)
            : 'Not recorded'}
        </dd>
        <dt>Output unit</dt>
        <dd>{rate ? unitLabel(rate.approval.output_unit_id) : 'Not recorded'}</dd>
        <dt>Included n</dt>
        <dd className="font-mono tabular-nums">{fit ? fit.n : 'Not recorded'}</dd>
        <dt>R²</dt>
        <dd className="font-mono tabular-nums">
          {!fit
            ? 'Not recorded'
            : fit.r_squared !== null
              ? fit.r_squared
              : fit.r_squared_reason === 'constant_response'
                ? 'Undefined — constant response'
                : fit.r_squared_reason === 'fit_unavailable' || fit.r_squared_reason === null
                  ? 'Undefined — fit unavailable'
                  : 'Undefined — reason unavailable'}
        </dd>
        <dt>Slope uncertainty</dt>
        <dd className="font-mono tabular-nums">{slopeUncertainty(fit, interval)}</dd>
        <dt>Actual included bounds</dt>
        <dd>
          {!fit
            ? 'Not recorded'
            : fit.n === 0
              ? 'No included observations'
              : `${fit.actual_start_hours} h to ${fit.actual_end_hours} h (native time)`}
        </dd>
        {scalar.accounting.nonpositive !== undefined && (
          <>
            <dt>Nonpositive exclusions</dt>
            <dd>{scalar.accounting.nonpositive}</dd>
          </>
        )}
      </dl>
      {rate && <p className="text-muted-foreground">{rate.approval.rationale}</p>}
    </section>
  );
}
