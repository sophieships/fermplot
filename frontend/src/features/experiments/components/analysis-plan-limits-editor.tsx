'use client';

import { useId, useState } from 'react';
import { z } from 'zod';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { components } from '@/lib/api/generated/openapi';
import { planBound, planResponseLabel, responseLimitLabel } from '../lib/analysis-plan-display';
import { designSelectClass } from '../lib/design-utils';

type Limit = components['schemas']['AnalysisPlanResponseLimit'];
type Responses = components['schemas']['AnalysisPlanRead']['equivalence_responses'];

const optionalBound = z
  .literal('')
  .transform(() => undefined)
  .or(planBound);

export function AnalysisPlanLimitsEditor({
  responses,
  limits,
  onChange,
}: {
  responses: Responses;
  limits: Limit[];
  onChange: (limits: Limit[]) => void;
}) {
  const id = useId();
  const activeResponses = responses.filter((item) => !item.retired);
  const [responseId, setResponseId] = useState(activeResponses[0]?.id ?? '');
  const [draft, setDraft] = useState<{ lower: string; upper: string } | null>(null);
  const response = activeResponses.find((item) => item.id === responseId);
  const selected = limits.find((item) => item.response_id === responseId);
  const inputs = draft ?? {
    lower: selected?.lower?.toString() ?? '',
    upper: selected?.upper?.toString() ?? '',
  };
  const lower = optionalBound.safeParse(inputs.lower.trim());
  const upper = optionalBound.safeParse(inputs.upper.trim());
  const log = response?.scale === 'log';
  const error =
    !lower.success || !upper.success
      ? 'Enter finite numbers.'
      : lower.data != null && upper.data != null && lower.data >= upper.data
        ? 'The lower bound must be below the upper bound.'
        : log && ((lower.data ?? 1) <= 0 || (upper.data ?? 1) <= 0)
          ? 'Bounds must be positive for a log-scale response.'
          : null;
  const canSet =
    response &&
    !error &&
    (lower.data != null || upper.data != null) &&
    (lower.data !== (selected?.lower ?? undefined) ||
      upper.data !== (selected?.upper ?? undefined));
  if (!activeResponses.length && !limits.length) return null;

  return (
    <section aria-labelledby={id} className="space-y-2 border-t pt-4">
      <h3 id={id} className="text-sm font-medium">
        Response limits
      </h3>
      {limits.length > 0 && (
        <ul className="divide-y rounded-md border">
          {limits.map((item) => {
            const declared = responses.find(({ id }) => id === item.response_id);
            const label = planResponseLabel(declared);
            return (
              <li
                key={item.response_id}
                className="flex items-center justify-between gap-2 p-2 text-sm"
              >
                <span className="[overflow-wrap:anywhere]">
                  {label} · {responseLimitLabel(item, declared?.unit_symbol)}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  aria-label={`Remove limits for ${label}`}
                  onClick={() => {
                    if (item.response_id === responseId) setDraft(null);
                    onChange(limits.filter((limit) => limit.response_id !== item.response_id));
                  }}
                >
                  Remove
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {response && (
        <>
          <label className="block space-y-1 text-sm">
            <span>Response</span>
            <select
              className={designSelectClass}
              value={responseId}
              onChange={(event) => {
                setResponseId(event.target.value);
                setDraft(null);
              }}
            >
              {activeResponses.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <div className="grid gap-2 sm:grid-cols-2">
            {(['lower', 'upper'] as const).map((bound) => (
              <label key={bound} className="space-y-1 text-sm">
                <span>
                  {bound === 'lower' ? 'Lower' : 'Upper'}
                  {response.unit_symbol ? ` (${response.unit_symbol})` : ''}
                </span>
                <Input
                  inputMode="decimal"
                  value={inputs[bound]}
                  aria-invalid={Boolean(error)}
                  aria-describedby={error ? `${id}-bounds-error` : undefined}
                  onChange={(event) => setDraft({ ...inputs, [bound]: event.target.value })}
                />
              </label>
            ))}
          </div>
          {error && (
            <p id={`${id}-bounds-error`} role="alert" className="text-error text-sm">
              {error}
            </p>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!canSet}
            onClick={() => {
              onChange([
                ...limits.filter((item) => item.response_id !== responseId),
                { response_id: responseId, lower: lower.data, upper: upper.data },
              ]);
              setDraft(null);
            }}
          >
            Set limits
          </Button>
        </>
      )}
    </section>
  );
}
