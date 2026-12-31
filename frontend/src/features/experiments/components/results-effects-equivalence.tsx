import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import type { EffectsFit, ResponseEffects } from '@/lib/api/endpoints/study-results';
import { comparisonFormatter } from '@/lib/format-measurement';
import { equivalenceMargin, equivalenceTargetKey } from '../lib/analysis-plan-display';
import { designSelectClass } from '../lib/design-utils';
import { formatPValue, percent, responseStatus } from '../lib/effects-display';
import { equivalenceComparisons, insideMargin, onMargin } from '../lib/printed-comparisons';
import { boundsText } from './results-effects-candidate';

type Equivalence = EffectsFit['equivalence'][number];

export const NO_MARGIN = 'Not assessed — no equivalence margin declared';

function targetDirection({ level, reference_level }: Equivalence['target']) {
  return `${level} vs ${reference_level}`;
}

function comparisonLabel({ factor, target }: Equivalence) {
  return `${factor ?? 'Unavailable factor'} ${targetDirection(target)}`;
}

export function verdict(entry: Equivalence, testLevel: number) {
  const { result } = entry;
  if (!result) return 'Contrast unavailable in this fit';
  const equivalent = result.verdict === 'equivalent';
  const label = equivalent ? 'Equivalent' : 'Not shown equivalent';
  if (onMargin(result)) return `${label} · On the margin at recorded precision`;
  const rounded = insideMargin(entry) !== equivalent;
  const pAgrees = result.p_value < testLevel === equivalent;
  if (!rounded && pAgrees) return label;
  const interval = rounded ? 'Before rounding, the TOST interval' : 'The TOST interval';
  return `${label} · ${interval} is ${equivalent ? '' : 'not '}strictly inside the margin.`;
}

function Declaration({ afterResults }: { afterResults: boolean }) {
  return afterResults ? (
    <Badge variant="status" tone="caution">
      Declared after results
    </Badge>
  ) : (
    <span className="text-muted-foreground text-xs">Declared before results</span>
  );
}

export function ComparisonEquivalence({
  fit,
  effect,
}: {
  fit: EffectsFit;
  effect: EffectsFit['effects'][number];
}) {
  if (!effect.factor || effect.best_call) return 'Not assessed';
  const entries = fit.equivalence.filter(
    ({ factor, target }) =>
      factor === effect.factor &&
      ((target.level === effect.level && target.reference_level === effect.reference) ||
        (target.level === effect.reference && target.reference_level === effect.level))
  );
  if (!entries.length) return NO_MARGIN;
  return entries.map((entry) => (
    <div key={equivalenceTargetKey(entry.target)}>
      {(entries.length > 1 || entry.target.level !== effect.level) &&
        `${targetDirection(entry.target)} · `}
      {verdict(entry, fit.test_level)} {entry.after_results && <Declaration afterResults />}
    </div>
  ));
}

function comparisonKey({ target }: Equivalence) {
  return JSON.stringify([target.factor_id, target.level, target.reference_level]);
}

export function EquivalenceScorecard({ responses }: { responses: ResponseEffects[] }) {
  const [selected, setSelected] = useState('');
  const entries = responses.flatMap(({ fit }) =>
    fit && !('kind' in fit)
      ? fit.equivalence.map((entry) => ({ ...entry, testLevel: fit.test_level }))
      : []
  );
  if (!entries.length) return null;
  const comparisons = new Map(entries.map((item) => [comparisonKey(item), comparisonLabel(item)]));
  const key = comparisons.has(selected) ? selected : comparisonKey(entries[0]);
  const byResponse = new Map(
    entries
      .filter((entry) => comparisonKey(entry) === key)
      .map((entry) => [entry.target.response_id, entry])
  );

  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium">Equivalence across responses</h3>
        {comparisons.size > 1 ? (
          <label className="max-w-full">
            <span className="sr-only">Equivalence comparison</span>
            <select
              className={designSelectClass}
              value={key}
              onChange={(event) => setSelected(event.target.value)}
            >
              {Array.from(comparisons, ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <span className="wrap-anywhere text-sm">{comparisons.get(key)}</span>
        )}
      </div>
      <div
        className="max-h-56 overflow-auto rounded-md border bg-card"
        role="region"
        aria-label="Equivalence across responses"
        tabIndex={0}
      >
        <table className="w-full text-left text-sm" aria-label={comparisons.get(key)}>
          <thead className="text-muted-foreground sticky top-0 border-b bg-card text-xs">
            <tr>
              {['Response', 'Contrast', 'Estimate', 'Margin', 'TOST interval', 'Equivalence'].map(
                (heading) => (
                  <th key={heading} scope="col" className="px-3 py-2 font-medium">
                    {heading}
                  </th>
                )
              )}
            </tr>
          </thead>
          <tbody className="divide-y">
            {responses.map((response) => {
              const entry = byResponse.get(response.response_id);
              const result = entry?.result;
              const unit = response.output_unit?.symbol;
              const ratio = response.scale === 'log';
              const scaleUnit = ratio ? '×' : unit;
              const format = comparisonFormatter(entry ? equivalenceComparisons(entry) : []);
              return (
                <tr key={response.response_id}>
                  <th scope="row" className="min-w-28 wrap-anywhere px-3 py-2 font-medium">
                    {response.label}
                  </th>
                  <td className="px-3 py-2">{ratio ? 'Ratio' : 'Difference'}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {result ? format(result.estimate, scaleUnit) : '—'}
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {entry ? equivalenceMargin(entry.target, unit) : '—'}
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {result
                      ? `${percent(result.interval_level)} · ${boundsText([result.low, result.high], scaleUnit, format)}`
                      : '—'}
                  </td>
                  <td className="px-3 py-2">
                    {entry ? (
                      <>
                        <div>{verdict(entry, entry.testLevel)}</div>
                        <Declaration afterResults={entry.after_results} />
                      </>
                    ) : response.fit && !('kind' in response.fit) ? (
                      NO_MARGIN
                    ) : (
                      `Unavailable · ${responseStatus(response)}`
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function EquivalenceResults({ fit, unit }: { fit: EffectsFit; unit?: string }) {
  if (!fit.equivalence.length) return null;
  const scaleUnit = fit.scale === 'log' ? '×' : unit;
  return (
    <>
      <h4 className="text-sm font-medium">Equivalence targets</h4>
      <ul className="divide-y rounded-md border">
        {fit.equivalence.map((entry) => {
          const { target, result, after_results } = entry;
          const format = comparisonFormatter(equivalenceComparisons(entry));
          return (
            <li
              className="space-y-1 px-3 py-2 text-sm [overflow-wrap:anywhere]"
              key={equivalenceTargetKey(target)}
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{comparisonLabel(entry)}</span>
                <Declaration afterResults={after_results} />
              </div>
              <dl className="flex flex-wrap gap-x-4 gap-y-1">
                <div>
                  <dt className="text-muted-foreground text-xs">Margin</dt>
                  <dd>{equivalenceMargin(target, unit)}</dd>
                </div>
                {result && (
                  <>
                    <div>
                      <dt className="text-muted-foreground text-xs">Estimate</dt>
                      <dd>{format(result.estimate, scaleUnit)}</dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground text-xs">
                        {percent(result.interval_level)} TOST interval
                      </dt>
                      <dd className="text-balance">
                        {boundsText([result.low, result.high], scaleUnit, format)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground text-xs">TOST p</dt>
                      <dd>{formatPValue(result.p_value, fit.test_level)}</dd>
                    </div>
                  </>
                )}
                <div>
                  <dt className="text-muted-foreground text-xs">Verdict</dt>
                  <dd>{verdict(entry, fit.test_level)}</dd>
                </div>
              </dl>
            </li>
          );
        })}
      </ul>
    </>
  );
}
