import type { AnalysisChoicesRead, ChoiceRecord } from '@/lib/api/endpoints/analysis-choices';
import type { components } from '@/lib/api/generated/openapi';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';

export const effectsModelLabels = {
  main_effects: 'Main effects',
  two_factor_interactions: 'Two-factor interactions',
  full_quadratic: 'Full quadratic',
} satisfies Record<components['schemas']['EffectsModel'], string>;

export function isEffectsModel(value: unknown): value is components['schemas']['EffectsModel'] {
  return typeof value === 'string' && Object.hasOwn(effectsModelLabels, value);
}

export function choiceOrigin(
  origin: ChoiceRecord['origin'],
  labels?: AnalysisChoicesRead['labels']
): string {
  switch (origin.kind) {
    case 'convention':
      return `Convention v${origin.version}`;
    case 'default':
      return `Rule ${origin.rule_id} v${origin.rule_version}`;
    case 'guarantee':
      return 'Guarantee';
    case 'person':
      return [
        origin.actor,
        origin.analysis_plan_revision == null
          ? (labels?.levels[origin.level] ?? humanizeCode(origin.level))
          : `Analysis plan revision ${origin.analysis_plan_revision}`,
        formatTimestamp(origin.time),
      ].join(' · ');
  }
}

export function choiceLabel(key: string, register?: AnalysisChoicesRead): string {
  return register?.choices[key]?.label ?? humanizeCode(key);
}
