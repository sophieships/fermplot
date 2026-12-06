import { Badge } from '@/components/ui/badge';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { formatMeasurement } from '@/lib/format-measurement';
import {
  equivalenceInterval,
  equivalenceMargin,
  equivalenceTargetKey,
} from '../lib/analysis-plan-display';
import { formatPValue, percent } from '../lib/effects-display';

export function EquivalenceResults({ fit, unit }: { fit: EffectsFit; unit?: string }) {
  if (!fit.equivalence.length) return null;
  const scaleUnit = fit.scale === 'log' ? '×' : unit;
  return (
    <>
      <h4 className="text-sm font-medium">Equivalence targets</h4>
      <ul className="divide-y rounded-md border">
        {fit.equivalence.map(({ target, factor, result, after_results }) => (
          <li
            className="space-y-1 px-3 py-2 text-sm [overflow-wrap:anywhere]"
            key={equivalenceTargetKey(target)}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">
                {factor ?? 'Unavailable factor'} {target.level} vs {target.reference_level}
              </span>
              {after_results && (
                <Badge variant="status" tone="caution">
                  Declared after results
                </Badge>
              )}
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
                    <dd>{formatMeasurement(result.estimate, scaleUnit)}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground text-xs">
                      {percent(result.interval_level)} interval
                    </dt>
                    <dd>{equivalenceInterval(result.low, result.high, scaleUnit)}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground text-xs">TOST p</dt>
                    <dd>{formatPValue(result.p_value)}</dd>
                  </div>
                </>
              )}
              <div>
                <dt className="text-muted-foreground text-xs">Verdict</dt>
                <dd>
                  {result
                    ? result.verdict === 'equivalent'
                      ? 'Equivalent'
                      : 'Not shown equivalent'
                    : 'Contrast unavailable in this fit'}
                </dd>
              </div>
            </dl>
          </li>
        ))}
      </ul>
    </>
  );
}
