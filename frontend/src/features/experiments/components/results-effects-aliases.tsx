import type { EffectsFit, EffectsScreeningFit } from '@/lib/api/endpoints/study-results';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { termLabel } from '../lib/effects-display';

type Interaction = EffectsFit['omitted_interactions'][number];
type Diagnostics = NonNullable<Interaction['planned']>;

function columnLabel(factors: string[], levels: (string | null)[]) {
  if (factors.length === 2 && factors[0] === factors[1]) return termLabel(factors);
  return termLabel(factors.map((factor, i) => `${factor} (${levels[i] ?? 'linear'})`));
}

function AliasFindings({
  factors,
  diagnostics: { aliases, projections },
  rows,
}: {
  factors: string[];
  diagnostics: Diagnostics;
  rows: string;
}) {
  const pairs = aliases.filter((alias) => !projections || alias.with_factors.length === 2);
  return (
    <div className="min-w-0 space-y-2">
      <h5 className="font-medium">{rows}</h5>
      {projections?.map(({ levels, exactly_confounded, shifts }) => {
        const column = columnLabel(factors, levels);
        return (
          <div key={JSON.stringify(levels)}>
            <div className="text-muted-foreground text-xs">
              {column} ·{' '}
              {exactly_confounded ? 'Exactly confounded with the model' : 'Not exactly confounded'}
            </div>
            {shifts.length ? (
              <table aria-label={`${rows} · ${column}`} className="w-full text-right tabular-nums">
                <thead className="border-b text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="py-1 text-left font-medium">
                      Coefficient
                    </th>
                    <th scope="col" className="px-2 font-medium">
                      Pairwise r
                    </th>
                    <th scope="col" className="font-medium">
                      Shift
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {shifts.map(
                    ({ factor, level, second_factor, second_level, correlation, coefficient }) => (
                      <tr key={JSON.stringify([factor, level, second_factor, second_level])}>
                        <th scope="row" className="py-1 text-left font-normal">
                          {factor == null
                            ? level == null
                              ? 'Intercept'
                              : `Block (${level})`
                            : second_factor != null
                              ? columnLabel([factor, second_factor], [level, second_level ?? null])
                              : columnLabel([factor], [level])}
                        </th>
                        <td className="px-2 font-mono">{formatMeasurementValue(correlation)}</td>
                        <td className="font-mono">{formatMeasurementValue(coefficient)}</td>
                      </tr>
                    )
                  )}
                </tbody>
              </table>
            ) : (
              <div>No coefficient shifts</div>
            )}
          </div>
        );
      })}
      {pairs.length > 0 && (
        <ul>
          {pairs.map(({ levels, with_factors, with_levels, correlation, kind }) => (
            <li key={JSON.stringify([levels, with_factors, with_levels])}>
              {columnLabel(factors, levels)} ·{' '}
              {kind === 'full' ? 'Fully aliased with' : 'Partially aliased with'}{' '}
              {columnLabel(with_factors, with_levels)} (r = {formatMeasurementValue(correlation)})
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function OmittedTerms({ fit }: { fit: EffectsFit | EffectsScreeningFit }) {
  const mains = 'kind' in fit ? [] : (fit.omitted_main_effects ?? []);
  const squares = 'kind' in fit ? [] : (fit.omitted_squares ?? []);
  const terms = [...mains, ...squares, ...fit.omitted_interactions];
  if (!terms.length) return null;
  const heading = squares.length
    ? 'Main effects, squares and interactions'
    : !mains.length
      ? 'Interactions'
      : fit.omitted_interactions.length
        ? 'Main effects and interactions'
        : 'Main effects';
  const fitted = 'kind' in fit ? fit.fitted_units : fit.units.length;
  const planned = 'kind' in fit ? fit.planned_units : fit.design_points.length;
  const missing = 'kind' in fit ? [] : fit.left_out.map((unit) => unit.unit_name);
  const projections = terms.flatMap((term) => term.projections ?? []);
  const original = terms.flatMap((term) => term.planned?.projections ?? []);
  return (
    <div className="space-y-2 text-sm">
      <h4 className="font-medium">{heading} assumed absent</h4>
      <div className="wrap-anywhere">
        Fitted rows{fitted != null && planned != null && ` (${fitted} of ${planned} planned units)`}
        {missing.length > 0 && ` · Missing response for ${missing.join(', ')}`}
      </div>
      {projections.length > 0 && (
        <div className="text-muted-foreground">
          Exactly confounded columns · {projections.filter((p) => p.exactly_confounded).length} of{' '}
          {projections.length} fitted
          {original.length > 0 &&
            ` · ${original.filter((p) => p.exactly_confounded).length} of ${original.length} planned`}
          <div>
            Coefficient shifts per +1 omitted {mains.length ? 'term' : 'interaction'} coefficient ·{' '}
            {fit.scale} scale
          </div>
          {fit.model !== 'full_quadratic' && (
            <div>Two-level comparison (−1 to +1) · 2 × coefficient shift</div>
          )}
          {terms.some((term) => (term.projections?.length ?? 0) > 1) && (
            <div>
              K categories (K − 1 at the named level, −1 elsewhere) · Shift vs first level = K ×
              coefficient shift
            </div>
          )}
        </div>
      )}
      <div className="divide-y rounded-md border bg-card px-3">
        {terms.map((term) => (
          <details
            key={JSON.stringify(term.factors)}
            className="wrap-anywhere"
            open={
              term.factors[0] === term.factors.at(-1) || terms.length === 1 || !term.projections
            }
          >
            <summary className="cursor-pointer rounded py-2 font-medium focus-visible:outline-2 focus-visible:outline-ring">
              {termLabel(term.factors)}
              {term.projections?.some((p) => p.exactly_confounded) &&
                ' · Exact confounding on fitted rows'}
            </summary>
            <div className={term.planned ? 'grid gap-4 pb-3 md:grid-cols-2' : 'pb-3'}>
              {term.planned && (
                <AliasFindings factors={term.factors} diagnostics={term.planned} rows="Planned" />
              )}
              <AliasFindings factors={term.factors} diagnostics={term} rows="Fitted" />
            </div>
          </details>
        ))}
      </div>
    </div>
  );
}
