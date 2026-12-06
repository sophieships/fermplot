import { z } from 'zod';
import type { components } from '@/lib/api/generated/openapi';

export const primaryQuestionLabels = {
  '': 'Not set',
  difference_from_control: 'Difference from the control',
  best_condition: 'Best condition',
} satisfies Record<components['schemas']['PrimaryQuestion'] | '', string>;

export const effectsModelLabels = {
  main_effects: 'Main effects',
  two_factor_interactions: 'Two-factor interactions',
  full_quadratic: 'Full quadratic',
} satisfies Record<components['schemas']['EffectsModel'], string>;

export function isEffectsModel(value: unknown): value is components['schemas']['EffectsModel'] {
  return typeof value === 'string' && Object.hasOwn(effectsModelLabels, value);
}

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
  '/convention_version': 'Convention version',
  '/document/effects_model': 'Effects model',
  '/document/factor_codings': 'Factor coding',
  '/document/primary_question': 'Primary question',
  '/document/schema_version': 'Schema version',
};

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

const historyCodings = z.array(
  z.object({ factor_id: z.string(), coding: z.enum(['number', 'categories']) })
);

export function planChangeLabel(
  { path, before, after }: components['schemas']['AnalysisPlanFieldChange'],
  factorNames: ReadonlyMap<string, string>
) {
  function label(value: unknown) {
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
