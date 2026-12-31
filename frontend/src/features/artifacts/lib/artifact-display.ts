import type { ArtifactFreshness, ArtifactScope, DataState } from '@/lib/api/endpoints/artifacts';
import { countLabel } from '@/lib/count-label';
import { CAUTION, NEUTRAL, type StatusMeta } from '@/lib/status';
import type { ArtifactKindName } from '@/lib/validation/artifacts.schema';

export const KIND_LABELS: Record<ArtifactKindName, string> = {
  'timeseries:v1': 'Time series',
  'treatment_comparison:v1': 'Treatment comparison',
  'response_table:v1': 'Response table',
  'kpi:v1': 'KPI',
  'effects:v1': 'Effects',
  'markdown:v1': 'Narrative',
};

export const DATA_STATE_LABELS: Record<DataState, string> = {
  fresh: 'Up to date',
  stale: 'Data changed',
  unavailable: 'Data unavailable',
};

export const OLDER_DEFINITION_LABEL = 'Shows an older version';
export const UNSUPPORTED_LABEL = 'Cannot display';
export const NOT_PREPARED_LABEL = 'No results yet';

export const DATA_STATE_REASON_LABELS: Record<ArtifactFreshness['reasons'][number], string> = {
  run_changed: 'a consumed run changed',
  catalogue_changed: 'the unit catalog changed',
  context_changed: 'the experiment context changed',
  condition_changed: 'a plotted condition changed',
  spec_changed: 'a response specification changed',
  method_changed: 'a method implementation changed',
  resolver_changed: 'the input resolver changed',
  plan_changed: 'the approved plan changed',
  analysis_plan_changed: 'the analysis plan changed',
  result_changed: 'a response has a newer result',
  run_archived: 'a consumed run was archived',
  experiment_archived: 'the experiment was archived',
  source_removed: 'a response this evidence pins was retired',
  citation_removed: 'the artifact a citation names was archived',
};

const BLOCKED: StatusMeta = {
  label: '',
  textClass: 'text-error',
  bgClass: 'bg-error-bg',
  border: 'solid',
};

export function freshnessReasons(freshness: ArtifactFreshness): string {
  if (freshness.reasons.length === 0) return '';
  return freshness.reasons
    .map((reason) =>
      Object.hasOwn(DATA_STATE_REASON_LABELS, reason)
        ? DATA_STATE_REASON_LABELS[reason]
        : 'An input changed'
    )
    .join(', ');
}

/**
 * At most one badge, and only when something needs attention; the most severe state names
 * the badge and the title lists every state that applies.
 */
export function freshnessBadges(
  freshness: ArtifactFreshness
): { meta: StatusMeta; title: string }[] {
  const reasons = freshnessReasons(freshness);
  const problems: { meta: StatusMeta; label: string; detail: string }[] = [];
  if (freshness.render_state === 'unsupported') {
    problems.push({ meta: BLOCKED, label: UNSUPPORTED_LABEL, detail: UNSUPPORTED_LABEL });
  }
  if (freshness.data_state !== 'fresh') {
    const label = Object.hasOwn(DATA_STATE_LABELS, freshness.data_state)
      ? DATA_STATE_LABELS[freshness.data_state]
      : 'Data status unknown';
    problems.push({
      meta:
        freshness.data_state === 'stale'
          ? CAUTION
          : freshness.data_state === 'unavailable'
            ? BLOCKED
            : NEUTRAL,
      label,
      detail: reasons ? `${label}: ${reasons}` : label,
    });
  }
  if (freshness.definition_state === 'older_version') {
    problems.push({ meta: CAUTION, label: OLDER_DEFINITION_LABEL, detail: OLDER_DEFINITION_LABEL });
  }
  if (
    (freshness.render_state !== 'supported' && freshness.render_state !== 'unsupported') ||
    (freshness.definition_state !== 'current' && freshness.definition_state !== 'older_version')
  ) {
    const label = 'Evidence status unknown';
    problems.push({ meta: NEUTRAL, label, detail: label });
  }
  const [first] = problems;
  if (!first) return [];
  return [
    {
      meta: { ...first.meta, label: first.label },
      title: problems.map((problem) => problem.detail).join('; '),
    },
  ];
}

/** What the head definition covers, in counts; empty when it names nothing explicitly. */
export function scopeLabel(scope: ArtifactScope | null): string {
  if (!scope) return '';
  return [
    scope.run_count === null ? null : countLabel(scope.run_count, 'run'),
    scope.metric_count === null ? null : countLabel(scope.metric_count, 'metric'),
    scope.response_count === null ? null : countLabel(scope.response_count, 'response'),
    scope.citation_count === null ? null : countLabel(scope.citation_count, 'citation'),
  ]
    .filter((part): part is string => part !== null)
    .join(' · ');
}
