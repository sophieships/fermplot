import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { comparisonFormatter, type MeasurementFormatter, NO_VALUE } from '@/lib/format-measurement';
import { blockLabel } from '@/lib/results-display';
import { percent } from '../lib/effects-display';
import { decisionNote, effectComparisons, effectDecisions } from '../lib/printed-comparisons';
import { ComparisonEquivalence, NO_MARGIN } from './results-effects-equivalence';

const detection = (detected: boolean) => (detected ? 'Detected' : 'Not detected');
const FIGURE = 'px-3 py-2 font-mono tabular-nums';

const ADJUSTMENT_LABELS = {
  dunnett: 'Dunnett-adjusted',
  hsu: 'Hsu-adjusted (comparisons with the best)',
  tukey_kramer: 'Tukey–Kramer-adjusted',
  pointwise: 'Pointwise',
};

const BEST_CALL_LABELS = {
  best: 'The best',
  not_best: 'Not the best',
  could_be_best: 'Could be the best',
};

export function EffectsTable({
  fit,
  label,
  unit,
}: {
  fit: EffectsFit;
  label: string;
  unit?: string;
}) {
  const show = (format: MeasurementFormatter) => (input: number | null) => {
    if (input === null) return '—';
    return fit.scale === 'log' ? `×${format(input)}` : format(input, unit);
  };
  const level = (input: string | null, factor: string | null) => {
    if (factor === null) return blockLabel(input);
    const symbol = fit.numeric_factor_units[factor];
    return input === null ? NO_VALUE : `${input}${symbol ? ` ${symbol}` : ''}`;
  };
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Effects for ${label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[800px] text-left text-sm">
        {!fit.equivalence.length && (
          <caption className="border-b px-3 py-2 text-left">
            <span className="font-medium">Equivalence</span> · {NO_MARGIN}
          </caption>
        )}
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Factor',
              'Comparison',
              'Estimate',
              `${percent(1 - fit.test_level)} interval`,
              'Difference test',
              ...(fit.equivalence.length ? ['Equivalence'] : []),
              'Detection threshold',
              `Effect detected ${percent(fit.power)} of the time, at the noise this experiment measured (estimate)`,
              'Coding',
            ].map((heading) => (
              <th key={heading} scope="col" className="px-3 py-2 font-medium">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {fit.effects.map((effect) => {
            const format = comparisonFormatter(effectComparisons(effect, fit.scale));
            const value = show(format);
            return (
              <tr
                key={JSON.stringify([
                  effect.factor,
                  effect.level,
                  effect.reference,
                  effect.adjustment,
                ])}
              >
                <th scope="row" className="px-3 py-2 text-left font-medium">
                  {effect.factor ?? 'Block'}
                </th>
                <td className="px-3 py-2">
                  {level(effect.level, effect.factor)} vs{' '}
                  {effect.best_call ? 'best of others' : level(effect.reference, effect.factor)}
                  {effect.best_vs_runner_up && (
                    <span className="text-muted-foreground block text-xs">Best vs runner-up</span>
                  )}
                  {effect.priority && (
                    <span className="text-muted-foreground block text-xs">
                      {effect.priority === 'primary' ? 'Primary' : 'Secondary'}
                    </span>
                  )}
                  {effect.adjustment && (
                    <span className="text-muted-foreground block text-xs">
                      {ADJUSTMENT_LABELS[effect.adjustment]}
                    </span>
                  )}
                </td>
                <td className={FIGURE}>{value(effect.estimate)}</td>
                <td className={FIGURE}>
                  {value(effect.low)} to {value(effect.high)}
                </td>
                <td className="px-3 py-2">
                  {effect.best_call
                    ? BEST_CALL_LABELS[effect.best_call]
                    : detection(effect.resolved)}
                  {decisionNote(format, effectDecisions(effect, fit.scale))}
                </td>
                {fit.equivalence.length > 0 && (
                  <td className="px-3 py-2">
                    <ComparisonEquivalence fit={fit} effect={effect} />
                  </td>
                )}
                <td className={FIGURE}>{value(effect.resolution_threshold)}</td>
                <td className={FIGURE}>{value(effect.detectable_effect)}</td>
                <td className="px-3 py-2 capitalize">
                  {effect.factor === null ? '—' : fit.factor_coding[effect.factor].kind}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
