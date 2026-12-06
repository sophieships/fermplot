import type { components } from '@/lib/api/generated/openapi';

export const primaryQuestionLabels = {
  '': 'Not set',
  difference_from_control: 'Difference from the control',
  best_condition: 'Best condition',
} satisfies Record<components['schemas']['PrimaryQuestion'] | '', string>;

export const effectsModelLabels = {
  main_effects: 'Main effects',
  two_factor_interactions: 'Two-factor interactions',
} satisfies Record<components['schemas']['EffectsModel'], string>;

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
  '/document/primary_question': 'Primary question',
  '/document/schema_version': 'Schema version',
};

function changeValue(path: string, value: unknown): string {
  if (value == null) return primaryQuestionLabels[''];
  if (
    path === '/document/effects_model' &&
    (value === 'main_effects' || value === 'two_factor_interactions')
  ) {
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

export function planChangeLabel({
  path,
  before,
  after,
}: components['schemas']['AnalysisPlanFieldChange']) {
  return `${fieldLabels[path] ?? path}: ${changeValue(path, before)} → ${changeValue(path, after)}`;
}
