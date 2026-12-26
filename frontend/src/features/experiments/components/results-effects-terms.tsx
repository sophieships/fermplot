import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { factorStratumLabels } from '../lib/analysis-plan-display';
import { formatPValue, termLabel } from '../lib/effects-display';

const FIGURE = 'px-3 py-2 font-mono tabular-nums';

export function TermsTable({ fit, label }: { fit: EffectsFit; label: string }) {
  const split = fit.terms.some((term) => term.error_stratum);
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Terms for ${label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[560px] text-left text-sm">
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Term',
              ...(split ? ['Error stratum'] : []),
              'F (Type II)',
              'df',
              'p',
              'Detection',
            ].map((heading) => (
              <th key={heading} scope="col" className="px-3 py-2 font-medium">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {fit.terms.map((term) => (
            <tr key={JSON.stringify(term.factors)}>
              <th scope="row" className="px-3 py-2 text-left font-medium">
                {termLabel(term.factors)}
                {term.level_sensitive && (
                  <span className="block text-xs text-warning">
                    Direction or detection depends on rounding the entered levels.
                  </span>
                )}
              </th>
              {split && (
                <td className="px-3 py-2">
                  {term.error_stratum ? factorStratumLabels[term.error_stratum] : '—'}
                </td>
              )}
              <td className={FIGURE}>
                {term.f_statistic === null ? '—' : formatMeasurementValue(term.f_statistic)}
              </td>
              <td className={FIGURE}>
                {term.numerator_df}, {term.denominator_df}
              </td>
              <td className={FIGURE}>{formatPValue(term.p_value, fit.test_level)}</td>
              <td className="px-3 py-2">{term.resolved ? 'Detected' : 'Not detected'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
