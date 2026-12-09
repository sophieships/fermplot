import type { BalanceResponsePreview } from '@/lib/api/endpoints/response-preview';
import { countLabel } from '@/lib/count-label';
import { formatMeasurement } from '@/lib/format-measurement';
import type { CellDisplay } from '@/lib/results-display';

export function BalancePreviewFacts({
  result,
  display,
  unit,
  roleLabel,
}: {
  result: BalanceResponsePreview['result'];
  display: CellDisplay | null;
  unit: string;
  roleLabel: (role: string) => string;
}) {
  const start = result.actual_start_hours;
  const end = result.actual_end_hours;
  const integrals = result.viable_cell_integrals;
  const reported = integrals?.reported;
  const readingTimes = reported?.reading_times_hours ?? [];
  const hasSpan = start !== null && end !== null;
  const standardError =
    result.method === 'growth_rate_on_amounts:v1' && result.interval_withheld === null
      ? result.fit?.standard_error
      : null;
  const repeats = Object.entries(result.repeat_disagreements).filter(([, rows]) => rows.length);
  if (!display && !hasSpan && standardError == null && !repeats.length) return null;

  return (
    <section
      aria-label="Preview result"
      className="border-primary space-y-3 rounded-md border-2 p-3"
    >
      <h3 className="text-sm font-medium">Preview, not saved</h3>
      {display && (
        <p className="text-lg font-medium">
          {integrals && 'IVCC '}
          {display.text}
          {display.detail && (
            <span className="text-muted-foreground ml-2 text-sm font-normal">{display.detail}</span>
          )}
        </p>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        {integrals && (
          <>
            <dt>Computed IVCD</dt>
            <dd>{formatMeasurement(integrals.ivcd_cell_days_per_l, 'cells·day/L')}</dd>
            {reported && (
              <>
                <dt>Reported IVCD</dt>
                <dd>
                  {formatMeasurement(reported.value_cell_days_per_l, 'cells·day/L')}
                  {readingTimes.length > 0 && (
                    <span className="text-muted-foreground block">
                      Readings at{' '}
                      {readingTimes.map((time) => formatMeasurement(time, 'h')).join(', ')}
                    </span>
                  )}
                </dd>
              </>
            )}
          </>
        )}
        {hasSpan && (
          <>
            <dt>Observations used</dt>
            <dd>
              {start} h to {end} h
            </dd>
          </>
        )}
        {standardError != null && (
          <>
            <dt>Fit standard error</dt>
            <dd>{formatMeasurement(standardError, unit)}</dd>
          </>
        )}
        {repeats.map(([role, rows]) => (
          <div key={role} className="col-span-2 grid grid-cols-subgrid">
            <dt>{roleLabel(role)}</dt>
            <dd>{countLabel(rows.length, 'repeat disagreement')}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
