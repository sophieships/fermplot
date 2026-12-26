import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import {
  comparisonFormatter,
  formatMeasurement,
  formatMeasurementValue,
} from '@/lib/format-measurement';
import { formatPValue } from '../lib/effects-display';
import { blockSpreadComparisons } from '../lib/printed-comparisons';

type FitChecks = EffectsFit['fit_checks'];

const FIT_CHECK_LABELS: Record<keyof FitChecks, string> = {
  pure_error: 'Pure error',
  lack_of_fit: 'Lack of fit',
  curvature: 'Curvature',
};

const FIT_CHECK_REASONS: Record<NonNullable<FitChecks['pure_error']['reason']>, string> = {
  no_repeated_design_points: 'No repeated design points',
  no_pure_error_df: 'No pure error degrees of freedom after fitting blocks',
  zero_pure_error: 'Pure error is zero',
  no_lack_of_fit_df: 'No lack-of-fit degrees of freedom',
  curvature_not_applicable: 'Requires two non-center levels per numeric factor and a center run',
  curvature_not_estimable: 'The design and model cannot isolate curvature',
  split_plot: 'Unavailable for split plots',
};

const FIT_WARNINGS: Record<Exclude<EffectsFit['warnings'][number], 'blocks_differ'>, string> = {
  lack_of_fit_resolved: 'Lack of fit detected. Model estimates may miss systematic variation.',
  curvature_resolved: 'Curvature detected. Center responses differ from the adjusted corner mean.',
};

export function FitChecksDetail({ fit, unit }: { fit: EffectsFit; unit?: string }) {
  const spread = fit.blocks_differ;
  const format = comparisonFormatter(blockSpreadComparisons(spread));
  return (
    <div className="space-y-2 text-sm">
      <h4 className="font-medium">Fit checks{fit.scale === 'log' ? ' (log scale)' : ''}</h4>
      <dl className="divide-y rounded-md border bg-card px-3">
        {(Object.keys(FIT_CHECK_LABELS) as (keyof FitChecks)[]).map((key) => {
          const check = fit.fit_checks[key];
          return (
            <div key={key} className="flex flex-wrap items-baseline gap-x-4 gap-y-1 py-2">
              <dt className="min-w-24 font-medium">{FIT_CHECK_LABELS[key]}</dt>
              {check.sum_of_squares !== null && (
                <dd className="font-mono tabular-nums">
                  SS {formatMeasurementValue(check.sum_of_squares)} · {check.df} df
                </dd>
              )}
              {check.f_statistic !== null && check.p_value !== null && (
                <dd className="font-mono tabular-nums">
                  F({check.df}, {fit.fit_checks.pure_error.df}){' '}
                  {formatMeasurementValue(check.f_statistic)} · p{' '}
                  {formatPValue(check.p_value, fit.test_level)}
                </dd>
              )}
              {check.reason && (
                <dd className="text-muted-foreground">{FIT_CHECK_REASONS[check.reason]}</dd>
              )}
            </div>
          );
        })}
      </dl>
      {fit.warnings.length > 0 && (
        <ul className="text-warning space-y-1">
          {fit.warnings
            .filter((warning) => warning !== 'blocks_differ')
            .map((warning) => (
              <li key={warning}>{FIT_WARNINGS[warning]}</li>
            ))}
          {spread && (
            <li>
              Blocks differ by{' '}
              {spread.ratio === null
                ? formatMeasurement(spread.difference, unit)
                : `a factor of ${format(spread.ratio)}`}{' '}
              (
              {spread.residual_sd_multiple === null
                ? 'residual SD is zero'
                : `${format(spread.residual_sd_multiple)} times the residual SD`}
              )
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
