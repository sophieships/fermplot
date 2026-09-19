import type { RateChoice } from '@/lib/validation/experiment-responses.schema';
import type { RetainedScalarResult, RetainedUnit } from '@/lib/validation/prepared-study.schema';

export function RateEvidence({
  scalar,
  rate,
  units,
}: {
  scalar: RetainedScalarResult;
  rate?: RateChoice;
  units: readonly RetainedUnit[];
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
              : 'Natural-log linear'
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
                : 'Undefined — fit unavailable'}
        </dd>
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
