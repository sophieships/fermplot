import { useId } from 'react';
import { Input } from '@/components/ui/input';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { effectsModelLabels, isEffectsModel } from '@/lib/choice-display';
import type { PlanResponse } from '../lib/analysis-plan-display';
import { designSelectClass, factorUnitLabel, UNIT_CAPACITY } from '../lib/design-utils';
import {
  type PlannerDraft,
  plannerResponseLabel,
  plannerTermLabel,
  plannerTerms,
  planningContrast,
  runBudget,
} from '../lib/planner-draft';

type Fields = {
  factors: Factor[];
  units: DesignCatalogUnit[];
  draft: PlannerDraft;
  update: (change: Partial<PlannerDraft>) => void;
};

function FactorSettings({ factors, units, draft, update }: Fields) {
  return (
    <fieldset className="min-w-0 divide-y rounded-md border bg-card px-3">
      <legend className="sr-only">Factor ranges</legend>
      {factors.map(({ id, name, active_version }, index) => {
        const unit = factorUnitLabel(active_version, units);
        return (
          <div
            key={id}
            className="grid grid-cols-3 items-end gap-2 py-3 @min-[36rem]:grid-cols-[minmax(9rem,1.5fr)_repeat(3,minmax(0,1fr))] @min-[36rem]:gap-4"
          >
            <div className="col-span-3 min-w-0 wrap-anywhere @min-[36rem]:col-span-1">
              <span className="mr-2 font-mono text-xs text-muted-foreground">X{index + 1}</span>
              <span className="font-medium">{name}</span>
              <span className="ml-2 text-xs text-muted-foreground">{unit}</span>
            </div>
            {(['low', 'high', 'step'] as const).map((field) => (
              <label key={field} className="min-w-0 space-y-1">
                <span className={index ? 'text-xs @min-[36rem]:sr-only' : 'text-xs'}>
                  <span className="sr-only">{name} </span>
                  {field === 'low' ? 'Low' : field === 'high' ? 'High' : 'Increment'}
                  <span className="sr-only"> ({unit})</span>
                </span>
                <Input
                  className="font-mono"
                  inputMode="decimal"
                  required={field !== 'step'}
                  placeholder={field === 'step' ? 'Optional' : undefined}
                  value={draft.factors[index][field]}
                  onChange={(event) =>
                    update({
                      factors: draft.factors.map((row) =>
                        row.factor_id === id ? { ...row, [field]: event.target.value } : row
                      ),
                    })
                  }
                />
              </label>
            ))}
          </div>
        );
      })}
    </fieldset>
  );
}

const grid = 'grid min-w-0 items-end gap-3 @min-[28rem]:grid-cols-2 @min-[44rem]:grid-cols-3';
const group = 'min-w-0 border-t pt-2 [&_legend]:pr-2 [&_legend]:font-medium';

export function PlannerFields(props: Fields & { responses: PlanResponse[] }) {
  const { draft, factors, responses, update } = props;
  const unit = draft.response?.scale === 'log' ? 'natural log' : draft.response?.unit_symbol;
  const suffix = unit ? ` · ${unit}` : '';
  const { terms, pairs } = plannerTerms(factors, draft);
  const wholeFamily = factors.length <= 6;
  const contrastId = useId();
  const contrast = planningContrast(draft.term);
  const change = Number(draft.change);
  const budget = runBudget(draft, terms.length + 1);

  function numberField(
    key: 'count' | 'reserve' | 'capacity' | 'seed' | 'centers' | 'noise' | 'change',
    title: string,
    min: number,
    max: number,
    step: 'any' | 1 = 1
  ) {
    return (
      <label className="min-w-0 space-y-1">
        <span>{title}</span>
        <Input
          className="font-mono"
          type="number"
          min={min}
          max={max}
          step={step}
          aria-describedby={key === 'change' ? contrastId : undefined}
          required
          value={
            key === 'count' || key === 'centers' || key === 'capacity' ? budget[key] : draft[key]
          }
          onChange={(event) => update({ [key]: event.target.value })}
        />
      </label>
    );
  }

  function options(ids: string[]) {
    return ids.map((term) => (
      <option key={term} value={term}>
        {plannerTermLabel(term.split(','), factors)}
      </option>
    ));
  }

  return (
    <>
      <FactorSettings {...props} />
      <div className={grid}>
        <label className="min-w-0 space-y-1">
          <span>Planning model</span>
          <select
            className={designSelectClass}
            value={draft.model}
            onChange={(event) => {
              const model = event.target.value;
              if (isEffectsModel(model)) {
                const interaction =
                  model === 'two_factor_interactions' && !wholeFamily ? pairs[0] : '';
                update({ model, interaction });
              }
            }}
          >
            {Object.entries(effectsModelLabels)
              .filter(
                ([model]) =>
                  (model !== 'two_factor_interactions' || pairs.length) &&
                  (model !== 'full_quadratic' || wholeFamily)
              )
              .map(([model, title]) => (
                <option key={model} value={model}>
                  {title}
                </option>
              ))}
          </select>
        </label>
        {draft.model === 'two_factor_interactions' && (
          <label className="min-w-0 space-y-1">
            <span>Included interactions</span>
            <select
              className={designSelectClass}
              value={draft.interaction}
              onChange={(event) =>
                update({ interaction: event.target.value, term: event.target.value || draft.term })
              }
            >
              {wholeFamily && <option value="">All pairs</option>}
              {options(pairs)}
            </select>
          </label>
        )}
        <label className="min-w-0 space-y-1">
          <span>Target term</span>
          <select
            className={designSelectClass}
            value={draft.term}
            onChange={(event) => update({ term: event.target.value })}
          >
            {options(terms)}
          </select>
        </label>
      </div>
      <fieldset className={group}>
        <legend className="max-w-full wrap-anywhere">
          {responses.length > 1 ? 'Planning response' : plannerResponseLabel(draft.response)}
        </legend>
        {responses.length > 1 && (
          <label className="mb-3 block space-y-1">
            <span className="sr-only">Planning response</span>
            <select
              className={designSelectClass}
              value={draft.response?.id}
              onChange={(event) =>
                update({ response: responses.find((item) => item.id === event.target.value) })
              }
            >
              {responses.map((item) => (
                <option key={item.id} value={item.id}>
                  {plannerResponseLabel(item)}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className={grid}>
          {numberField('noise', `Noise (residual SD)${suffix}`, 0, 1e100, 'any')}
          {numberField(
            'change',
            `Meaningful ${contrast.label}${suffix}`,
            0,
            contrast.divisor * 1e100,
            'any'
          )}
          <label className="min-w-0 space-y-1">
            <span>Coded coefficient magnitude{suffix}</span>
            <output className="flex min-h-9 items-center rounded-md bg-muted px-3 py-1 font-mono wrap-anywhere">
              {change > 0
                ? contrast.divisor === 1
                  ? change
                  : `${change} ÷ ${contrast.divisor} = ${change / contrast.divisor}`
                : contrast.divisor === 1
                  ? 'Curvature'
                  : `Change ÷ ${contrast.divisor}`}
            </output>
          </label>
        </div>
        <div id={contrastId} className="mt-2 text-xs text-muted-foreground">
          {contrast.definition} Hold all other factors at their midpoints.
        </div>
      </fieldset>
      <fieldset className={group}>
        <legend>Run budget and order</legend>
        <div className={grid}>
          {numberField('count', 'Runs including centers', 2, 128)}
          {numberField('centers', 'Center runs', 0, 126)}
          <label className="min-w-0 space-y-1">
            <span>Center placement</span>
            <select
              className={designSelectClass}
              value={draft.placement}
              onChange={(event) =>
                update({ placement: event.target.value === 'spaced' ? 'spaced' : 'random' })
              }
            >
              <option value="random">Random</option>
              <option value="spaced">Evenly spaced</option>
            </select>
          </label>
          {numberField('capacity', 'Total capacity', 2, UNIT_CAPACITY)}
          {numberField('reserve', 'Reserve for confirmation', 0, UNIT_CAPACITY - 2)}
          {numberField('seed', 'Run order seed', 0, 2147483647)}
        </div>
      </fieldset>
    </>
  );
}
