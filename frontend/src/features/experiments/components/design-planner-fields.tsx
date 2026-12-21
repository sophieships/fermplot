import { useId, useRef } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { effectsModelLabels, isEffectsModel } from '@/lib/choice-display';
import { countLabel } from '@/lib/count-label';
import type { PlanResponse } from '../lib/analysis-plan-display';
import { designSelectClass, factorUnitLabel, UNIT_CAPACITY } from '../lib/design-utils';
import {
  type PlannerDraft,
  plannerResponseLabel,
  plannerTermLabel,
  plannerTerms,
  planningContrast,
  quadraticTooLarge,
  runBudget,
} from '../lib/planner-draft';
import { CategoryFields, MixedDirection } from './design-planner-category';
import { plannerBlock } from './design-planner-table';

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
            className="grid grid-cols-[repeat(2,minmax(0,1fr))_minmax(6.5rem,1fr)] items-end gap-2 py-3 @min-[36rem]:grid-cols-[minmax(9rem,1.5fr)_repeat(3,minmax(0,1fr))] @min-[36rem]:gap-4"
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

function AdditionBlock({ draft, update }: Pick<Fields, 'draft' | 'update'>) {
  const { blocks } = draft;
  return (
    <>
      <label className="min-w-0 space-y-1">
        <span>Block for additions</span>
        <select
          className={designSelectClass}
          value={draft.block === null ? 'new' : blocks.indexOf(draft.block)}
          onChange={(event) =>
            update({
              block: event.target.value === 'new' ? null : blocks[Number(event.target.value)],
            })
          }
        >
          {blocks.map((label, index) => (
            <option key={label} value={index}>
              {label || draft.hasUnlabeledBlock
                ? plannerBlock(label || null)
                : 'New unlabeled block'}
            </option>
          ))}
          <option value="new">New block…</option>
        </select>
      </label>
      {draft.block === null && (
        <label className="min-w-0 space-y-1">
          <span>New block label</span>
          <Input
            required
            maxLength={120}
            value={draft.newBlock}
            onChange={(event) => update({ newBlock: event.target.value })}
          />
        </label>
      )}
    </>
  );
}

export function PlannerFields(props: Fields & { responses: PlanResponse[] }) {
  const { draft, factors, responses, update } = props;
  const followUp = draft.plannedCount > 0;
  const scale = draft.response?.scale ?? draft.scale;
  const unit = scale === 'log' ? 'natural log' : draft.response?.unit_symbol;
  const suffix = unit ? ` · ${unit}` : '';
  const { terms, pairs } = plannerTerms(factors, draft);
  const { category } = draft;
  const requireScale = draft.sizing || !!category;
  const tooLarge = category && quadraticTooLarge(draft.factors.length, category.levels.length);
  const wholeFamily = factors.length <= 6;
  const contrastId = useId();
  const contrast = planningContrast(draft.term);
  const change = Number(draft.change);
  const budget = runBudget(draft, terms.length + 1);
  const minimumRuns = draft.sizing || followUp ? 1 : 2;
  const focusNoise = useRef<number | null>(null);

  function resizeNoise(noise: string[], index = noise.length - 1) {
    focusNoise.current = Math.min(index, noise.length - 1);
    update({ noise });
  }

  function numberField(
    key:
      | 'count'
      | 'reserve'
      | 'capacity'
      | 'seed'
      | 'centers'
      | 'change'
      | 'target'
      | 'halfWidth'
      | 'margin'
      | 'difference'
      | 'pilotSd'
      | 'pilotDf'
      | 'confidence'
      | number,
    title: string,
    min: number,
    max: number,
    step: 'any' | 1 = 1
  ) {
    return (
      <label className="min-w-0 flex-1 space-y-1 wrap-anywhere">
        <span>{title}</span>
        <Input
          ref={(input) => {
            if (input && key === focusNoise.current) {
              focusNoise.current = null;
              input.focus();
            }
          }}
          className="font-mono"
          type="number"
          min={min}
          max={max}
          step={step}
          aria-describedby={
            ['change', 'difference', 'halfWidth', 'margin'].includes(String(key))
              ? contrastId
              : undefined
          }
          required={!(draft.sizing && draft.pilot && key === 0 && draft.noise.length === 1)}
          value={
            typeof key === 'number'
              ? draft.noise[key]
              : key === 'count' || key === 'centers' || key === 'capacity'
                ? budget[key]
                : draft[key]
          }
          onChange={(event) => {
            const value = event.target.value;
            update(
              typeof key === 'number'
                ? { noise: draft.noise.map((sd, index) => (key === index ? value : sd)) }
                : { [key]: value }
            );
          }}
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
      <FactorSettings {...props} factors={factors.filter(({ kind }) => kind === 'numeric')} />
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
                <option key={model} value={model} disabled={model === 'full_quadratic' && tooLarge}>
                  {title}
                  {model === 'full_quadratic' && tooLarge && ' · exceeds 128 runs'}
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
      {category && (
        <CategoryFields category={category} factors={factors} term={draft.term} update={update} />
      )}
      <fieldset className={group}>
        <legend className="max-w-full wrap-anywhere">
          {followUp
            ? 'Baseline and response'
            : responses.length > 1
              ? 'Planning response'
              : plannerResponseLabel(draft.response, draft.scale)}
        </legend>
        {(followUp || responses.length > 1) && (
          <label className="mb-3 block space-y-1">
            <span className="sr-only">
              {followUp ? 'Count toward baseline' : 'Planning response'}
            </span>
            <select
              className={designSelectClass}
              value={draft.response?.id ?? ''}
              onChange={(event) =>
                update({ response: responses.find((item) => item.id === event.target.value) })
              }
            >
              {followUp && <option value="">All eligible planned units</option>}
              {responses.map((item) => (
                <option key={item.id} value={item.id}>
                  {followUp && 'Current results · '}
                  {plannerResponseLabel(item)}
                </option>
              ))}
            </select>
          </label>
        )}
        {!followUp && !draft.response && (
          <label className="mb-3 block space-y-1">
            <span>Analysis scale</span>
            <select
              className={designSelectClass}
              required={requireScale}
              value={draft.scale}
              onChange={(event) => {
                const scale = event.target.value;
                if (scale === '' || scale === 'raw' || scale === 'log') update({ scale });
              }}
            >
              <option value="" disabled={requireScale}>
                {requireScale ? 'Choose a scale' : 'Unspecified'}
              </option>
              <option value="raw">Raw response units</option>
              <option value="log">Natural log · differences are log ratios</option>
            </select>
          </label>
        )}
        {draft.sizing ? (
          scale && (
            <div className={grid}>
              <label className="min-w-0 space-y-1">
                <span>Goal</span>
                <select
                  className={designSelectClass}
                  value={draft.goal}
                  onChange={(event) => {
                    const goal = event.target.value;
                    if (goal === 'detection' || goal === 'precision' || goal === 'equivalence')
                      update({ goal });
                  }}
                >
                  <option value="detection">Detection · two-sided 5% test</option>
                  <option value="precision">Precision · 95% interval</option>
                  <option value="equivalence">Equivalence · 90% interval</option>
                </select>
              </label>
              {numberField(
                'target',
                draft.goal === 'precision' ? 'Target probability (%)' : 'Target power (%)',
                0,
                100,
                'any'
              )}
              {draft.goal === 'detection' &&
                numberField('change', `Change to detect (absolute)${suffix}`, 1e-100, 1e100, 'any')}
              {draft.goal === 'precision' &&
                numberField(
                  'halfWidth',
                  `Maximum 95% CI half-width${suffix}`,
                  1e-100,
                  1e100,
                  'any'
                )}
              {draft.goal === 'equivalence' && (
                <>
                  {numberField('margin', `Equivalence margin (±)${suffix}`, 1e-100, 1e100, 'any')}
                  {numberField(
                    'difference',
                    `True difference (signed)${suffix}`,
                    -1e100,
                    1e100,
                    'any'
                  )}
                </>
              )}
            </div>
          )
        ) : category ? (
          <div className={grid}>
            {numberField(0, `Noise (residual SD)${suffix}`, 1e-100, 1e100, 'any')}
            {numberField('change', `Full contrast magnitude${suffix}`, 1e-100, 1e100, 'any')}
          </div>
        ) : (
          <div className={grid}>
            {numberField(0, `Noise (residual SD)${suffix}`, 0, 1e100, 'any')}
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
        )}
        <div id={contrastId} className="mt-2 text-xs text-muted-foreground">
          {category ? (
            <MixedDirection category={category} factors={factors} term={draft.term} />
          ) : (
            <>
              {draft.sizing ? contrast.contrast : contrast.definition} Hold all other factors at
              their midpoints.
            </>
          )}
          {scale === 'log' && ' Differences are natural logs of ratios.'}
        </div>
      </fieldset>
      {draft.sizing && scale && (
        <fieldset className={group}>
          <legend>Run-to-run noise{suffix}</legend>
          <div className={grid}>
            {draft.noise.map((_, index) => (
              <div key={index} className="flex items-end gap-1">
                {numberField(
                  index,
                  `Residual SD ${index + 1}${draft.pilot && draft.noise.length === 1 ? ' (optional)' : ''}`,
                  1e-100,
                  1e100,
                  'any'
                )}
                {draft.noise.length > 1 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    aria-label={`Remove SD ${index + 1}`}
                    onClick={() =>
                      resizeNoise(
                        draft.noise.filter((_, i) => i !== index),
                        index
                      )
                    }
                  >
                    Remove
                  </Button>
                )}
              </div>
            ))}
            {draft.noise.length < 4 && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="justify-self-start"
                onClick={() => resizeNoise([...draft.noise, ''])}
              >
                Add SD
              </Button>
            )}
          </div>
          <label className="my-3 flex items-center gap-2">
            <input
              type="checkbox"
              className="accent-primary"
              checked={draft.pilot}
              onChange={(event) => update({ pilot: event.target.checked })}
            />
            Use an independent Gaussian pilot and assume its residual variance transfers to these
            runs
          </label>
          {draft.pilot && (
            <div className={grid}>
              {numberField('pilotSd', `Pilot residual SD${suffix}`, 1e-100, 1e100, 'any')}
              {numberField('pilotDf', 'Pilot residual df', 1, 1000000)}
              {numberField('confidence', 'One-sided confidence (%)', 50, 100, 'any')}
            </div>
          )}
        </fieldset>
      )}
      <fieldset className={group}>
        <legend>
          Run budget and order
          {followUp &&
            ` · ${countLabel(draft.plannedCount, 'active planned unit')} · unassigned runs also count, including archived runs`}
        </legend>
        <div className={grid}>
          {!draft.sizing &&
            numberField(
              'count',
              followUp ? 'Additions including centers' : 'Runs including centers',
              minimumRuns,
              128
            )}
          {!draft.sizing &&
            numberField(
              'centers',
              category ? 'Numeric center runs' : 'Center runs',
              0,
              followUp ? 128 : 126
            )}
          {(!draft.sizing || draft.model === 'full_quadratic') && (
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
          )}
          {numberField('capacity', 'Total capacity', minimumRuns, UNIT_CAPACITY)}
          {numberField('reserve', 'Reserve for confirmation', 0, UNIT_CAPACITY - minimumRuns)}
          {numberField('seed', 'Run order seed', 0, 2147483647)}
          {followUp && <AdditionBlock draft={draft} update={update} />}
        </div>
      </fieldset>
    </>
  );
}
