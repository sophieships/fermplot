import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';
import { effectsModelLabels, isEffectsModel } from '@/lib/choice-display';
import { formatMeasurement } from '@/lib/format-measurement';

type EquivalenceTarget = components['schemas']['AnalysisPlanEquivalenceTarget'];
type ResponseLimit = components['schemas']['AnalysisPlanResponseLimit'];
type PlanControl = components['schemas']['AnalysisPlanControl'];
export type PlanResponse = components['schemas']['AnalysisPlanResponseOption'];

export const planBound = z.string().trim().min(1).transform(Number).pipe(z.number());

export function planResponseLabel(response?: PlanResponse) {
  if (!response) return 'Response';
  return response.retired ? `${response.label} (retired)` : response.label;
}

export function controlLabel(control: PlanControl | null): string {
  if (control === null) return 'Not recorded';
  if (control.status === 'none') return 'No control';
  const values = control.factors
    .map(({ factor_name, value }) =>
      value === null
        ? `${factor_name} (planned values missing or different)`
        : `${factor_name} = ${value}`
    )
    .join(', ');
  return control.status === 'ambiguous' ? `Ambiguous · ${values || 'No factors'}` : values;
}

export function responseLimitLabel({ lower, upper }: ResponseLimit, unit?: string | null) {
  const suffix = unit ? ` ${unit}` : '';
  if (lower == null) return `Upper ${upper}${suffix}`;
  if (upper == null) return `Lower ${lower}${suffix}`;
  return `${lower} to ${upper}${suffix}`;
}

export function equivalenceTargetKey(target: EquivalenceTarget) {
  return JSON.stringify([
    target.response_id,
    target.factor_id,
    target.level,
    target.reference_level,
  ]);
}

export function equivalenceMargin(target: EquivalenceTarget, unit?: string) {
  if (target.ratio_low != null) return `${target.ratio_low} to ${target.ratio_high}×`;
  return `${target.low} to ${target.high}${unit ? ` ${unit}` : ''}`;
}

export function equivalenceInterval(low: number, high: number, unit?: string) {
  return `${formatMeasurement(low)} to ${formatMeasurement(high, unit)}`;
}

export const primaryQuestionLabels = {
  '': 'Not set',
  difference_from_control: 'Difference from the control',
  best_condition: 'Best condition',
} satisfies Record<components['schemas']['PrimaryQuestion'] | '', string>;

export const factorCodingLabels = {
  number: 'Number',
  categories: 'Categories',
} satisfies Record<components['schemas']['FactorCoding'], string>;

export function factorCodingSuggestionLabel(coding: components['schemas']['FactorCoding'] | null) {
  return coding ? `${factorCodingLabels[coding]} (suggested)` : 'Use design suggestion';
}

export function effectsSuggestionLabel(
  suggestion: components['schemas']['EffectsModelSuggestion'] | null
) {
  if (!suggestion) return 'Use design suggestion';
  const model = effectsModelLabels[suggestion.model];
  return suggestion.reason === 'screening_design'
    ? `${model} (suggested for screening)`
    : `${model} (suggested)`;
}

const firstUseLabels: Record<string, string> = {
  backfill: 'migration',
  'experiment.analysis_plan.revise': 'an analysis plan revision',
  'experiment.conditions.edit': 'a condition edit',
  'experiment.duplicate': 'duplication',
  'experiment.factors.edit': 'a factor edit',
  'experiment.responses.write': 'a response edit',
  'experiment.runs.bind': 'a run assignment',
  'experiment.runs.move': 'a run move',
  'experiment.start': 'starting the experiment',
  'experiment.units.edit': 'a planned unit edit',
};

export function firstUseLabel(operation: string | null): string {
  if (!operation) return 'Started';
  const label = Object.hasOwn(firstUseLabels, operation) ? firstUseLabels[operation] : operation;
  return `Started by ${label}`;
}

const fieldLabels: Record<string, string> = {
  '/control': 'Control',
  '/convention_version': 'Convention version',
  '/document/constrain_candidates': 'Constrain candidates by response limits',
  '/document/effects_model': 'Effects model',
  '/document/model_factor_ids': 'Model factors',
  '/document/interaction_factor_ids': 'Selected interaction',
  '/document/equivalence_targets': 'Equivalence targets',
  '/document/factor_strata': 'Factor strata',
  '/document/factor_codings': 'Factor coding',
  '/document/primary_question': 'Primary question',
  '/document/response_limits': 'Response limits',
  '/document/schema_version': 'Schema version',
};

export function modelSelectionLabel(
  {
    model_factor_ids,
    interaction_factor_ids,
  }: Pick<components['schemas']['AnalysisPlanV1'], 'model_factor_ids' | 'interaction_factor_ids'>,
  names: ReadonlyMap<string, string>
) {
  const name = (id: string) => names.get(id) ?? id;
  return [model_factor_ids?.map(name).join(', '), interaction_factor_ids?.map(name).join(' × ')]
    .filter(Boolean)
    .join(' · ');
}

function changeValue(path: string, value: unknown): string {
  if (value == null) return primaryQuestionLabels[''];
  if (path === '/document/effects_model' && isEffectsModel(value)) {
    return effectsModelLabels[value];
  }
  if (
    path === '/document/primary_question' &&
    (value === 'difference_from_control' || value === 'best_condition')
  ) {
    return primaryQuestionLabels[value];
  }
  return typeof value === 'string' ? value : JSON.stringify(value);
}

const historyControl = z
  .object({
    status: z.enum(['none', 'identified', 'ambiguous']),
    factors: z.array(
      z.object({ factor_id: z.string(), factor_name: z.string(), value: z.string().nullable() })
    ),
  })
  .nullable();

const historyCodings = z.array(
  z.object({ factor_id: z.string(), coding: z.enum(['number', 'categories']) })
);

const historyTargets = z.array(
  z.object({
    response_id: z.string(),
    factor_id: z.string(),
    level: z.string(),
    reference_level: z.string(),
    low: z.number().optional(),
    high: z.number().optional(),
    ratio_low: z.number().optional(),
    ratio_high: z.number().optional(),
  })
);

const historyLimits = z.array(
  z.object({ response_id: z.string(), lower: z.number().optional(), upper: z.number().optional() })
);

const historyStrata = z.array(
  z.object({ factor_id: z.string(), stratum: z.enum(['whole_plot', 'sub_plot']) })
);

export const factorStratumLabels = {
  whole_plot: 'Whole plot',
  sub_plot: 'Sub-plot',
} satisfies Record<components['schemas']['FactorStratum'], string>;

export function planChangeLabel(
  { path, before, after }: components['schemas']['AnalysisPlanFieldChange'],
  factorNames: ReadonlyMap<string, string>,
  responses: ReadonlyMap<string, PlanResponse>
) {
  function label(value: unknown) {
    if (path === '/control') {
      const parsed = historyControl.safeParse(value);
      if (parsed.success) return controlLabel(parsed.data);
    }
    if (path === '/document/model_factor_ids' || path === '/document/interaction_factor_ids') {
      const ids = z.array(z.string()).safeParse(value);
      const pair = path === '/document/interaction_factor_ids';
      if (ids.success && ids.data.length) {
        return ids.data.map((id) => factorNames.get(id) ?? id).join(pair ? ' × ' : ', ');
      }
      return pair ? 'No selected pair' : 'All factors';
    }
    if (path === '/document/response_limits') {
      const parsed = historyLimits.safeParse(value);
      if (parsed.success) {
        return parsed.data
          .map((item) => {
            const response = responses.get(item.response_id);
            return `${planResponseLabel(response)} (${responseLimitLabel(item, response?.unit_symbol)})`;
          })
          .join(', ');
      }
    }
    if (path === '/document/equivalence_targets') {
      const parsed = historyTargets.safeParse(value);
      if (parsed.success) {
        return parsed.data
          .map(
            (item) =>
              `${planResponseLabel(responses.get(item.response_id))} · ${factorNames.get(item.factor_id) ?? item.factor_id} ${item.level} vs ${item.reference_level} (${equivalenceMargin(item)})`
          )
          .join(', ');
      }
    }
    if (path === '/document/factor_strata') {
      const parsed = historyStrata.safeParse(value);
      if (parsed.success) {
        return parsed.data
          .map(
            ({ factor_id, stratum }) =>
              `${factorNames.get(factor_id) ?? factor_id} (${factorStratumLabels[stratum]})`
          )
          .join(', ');
      }
    }
    if (path === '/document/factor_codings') {
      const parsed = historyCodings.safeParse(value);
      if (parsed.success) {
        return parsed.data
          .map(
            ({ factor_id, coding }) =>
              `${factorNames.get(factor_id) ?? factor_id} (${factorCodingLabels[coding]})`
          )
          .join(', ');
      }
    }
    return changeValue(path, value);
  }

  return `${fieldLabels[path] ?? path}: ${label(before)} → ${label(after)}`;
}
