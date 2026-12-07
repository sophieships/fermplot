'use client';

import { useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { components } from '@/lib/api/generated/openapi';
import {
  equivalenceMargin,
  equivalenceTargetKey,
  planBound,
  planResponseLabel,
} from '../lib/analysis-plan-display';
import { designSelectClass } from '../lib/design-utils';

type Target = components['schemas']['AnalysisPlanEquivalenceTarget'];
type Options = Pick<
  components['schemas']['AnalysisPlanRead'],
  'equivalence_factors' | 'equivalence_responses'
>;

export function AnalysisPlanEquivalenceEditor({
  options: { equivalence_factors: factors, equivalence_responses: responses },
  targets,
  onChange,
}: {
  options: Options;
  targets: Target[];
  onChange: (targets: Target[]) => void;
}) {
  const id = useId();
  const activeResponses = responses.filter((item) => !item.retired);
  const [responseId, setResponse] = useState(activeResponses[0]?.id ?? '');
  const [factorId, setFactor] = useState(factors[0]?.id ?? '');
  const [level, setLevel] = useState('');
  const [reference, setReference] = useState('');
  const [low, setLow] = useState('');
  const [high, setHigh] = useState('');
  const response = activeResponses.find(({ id }) => id === responseId);
  const factor = factors.find(({ id }) => id === factorId);
  const ratio = response?.scale === 'log';
  const lower = planBound.safeParse(low).data;
  const upper = planBound.safeParse(high).data;
  const target =
    response &&
    factor &&
    level &&
    reference &&
    level !== reference &&
    lower !== undefined &&
    upper !== undefined &&
    (ratio ? 0 < lower && lower < 1 && 1 < upper : lower < 0 && 0 < upper)
      ? {
          response_id: response.id,
          factor_id: factor.id,
          level,
          reference_level: reference,
          ...(ratio ? { ratio_low: lower, ratio_high: upper } : { low: lower, high: upper }),
        }
      : null;
  const duplicate =
    target && targets.some((item) => equivalenceTargetKey(item) === equivalenceTargetKey(target));
  if (!targets.length && (!activeResponses.length || !factors.length)) return null;

  return (
    <section aria-labelledby={id} className="space-y-2 border-t pt-4">
      <h3 id={id} className="text-sm font-medium">
        Equivalence targets
      </h3>
      {targets.length > 0 && (
        <ul className="divide-y rounded-md border">
          {targets.map((item, index) => {
            const responseLabel = planResponseLabel(
              responses.find(({ id }) => id === item.response_id)
            );
            const factorLabel = factors.find(({ id }) => id === item.factor_id)?.name;
            const label = `${responseLabel} · ${factorLabel ?? item.factor_id} ${item.level} vs ${item.reference_level}`;
            return (
              <li
                key={equivalenceTargetKey(item)}
                className="flex items-center justify-between gap-2 p-2 text-sm"
              >
                <span className="[overflow-wrap:anywhere]">
                  {label} · {equivalenceMargin(item)}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  aria-label={`Remove target ${label}`}
                  onClick={() => onChange(targets.filter((_, i) => i !== index))}
                >
                  Remove
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {activeResponses.length > 0 && factors.length > 0 && (
        <>
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="space-y-1 text-sm">
              <span>Response</span>
              <select
                className={designSelectClass}
                value={responseId}
                onChange={(event) => {
                  setResponse(event.target.value);
                  setLow('');
                  setHigh('');
                }}
              >
                {activeResponses.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span>Factor</span>
              <select
                className={designSelectClass}
                value={factorId}
                onChange={(event) => {
                  setFactor(event.target.value);
                  setLevel('');
                  setReference('');
                }}
              >
                {factors.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            {(
              [
                ['Level', level, setLevel, reference],
                ['Reference level', reference, setReference, level],
              ] as const
            ).map(([label, value, change, other]) => (
              <label key={label} className="space-y-1 text-sm">
                <span>{label}</span>
                <select
                  className={designSelectClass}
                  value={value}
                  onChange={(event) => change(event.target.value)}
                >
                  <option value="">Select a level</option>
                  {factor?.levels.map((item) => (
                    <option key={item} value={item} disabled={item === other}>
                      {item}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            {(
              [
                [ratio ? 'Lower ratio' : 'Lower difference', low, setLow],
                [ratio ? 'Upper ratio' : 'Upper difference', high, setHigh],
              ] as const
            ).map(([label, value, change]) => (
              <label key={label} className="space-y-1 text-sm">
                <span>{label}</span>
                <Input
                  type="number"
                  step="any"
                  value={value}
                  onChange={(event) => change(event.target.value)}
                />
              </label>
            ))}
          </div>
          <p className="text-muted-foreground text-xs">
            {duplicate
              ? 'This contrast already has a target.'
              : ratio
                ? '0 < lower ratio < 1 < upper ratio'
                : 'Lower difference < 0 < upper difference'}
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!target || Boolean(duplicate)}
            onClick={() => {
              if (!target) return;
              onChange([...targets, target]);
              setLow('');
              setHigh('');
            }}
          >
            Add target
          </Button>
        </>
      )}
    </section>
  );
}
