import type { StatusMeta } from '@/lib/status';
import type {
  ArtifactFreshness,
  ArtifactKindName,
  ArtifactRequestState,
  DataState,
  DataStateReason,
  DefinitionState,
  RenderState,
} from '@/lib/validation/artifacts.schema';

export const KIND_LABELS: Record<ArtifactKindName, string> = {
  'timeseries:v1': 'Time series',
  'response_table:v1': 'Response table',
  'kpi:v1': 'KPI',
  'markdown:v1': 'Narrative',
};

export const KIND_DESCRIPTIONS: Record<ArtifactKindName, string> = {
  'timeseries:v1':
    'A bounded selection of runs and metrics, saved with its exact retained points, gaps and counts.',
  'response_table:v1':
    'One page of a prepared study matrix, saved with its cohort totals and scalar pins.',
  'kpi:v1':
    'One approved summary statistic of one response, saved with the scalars that produced it.',
  'markdown:v1':
    'A sanitized narrative whose citations name exact saved evidence.',
};

export const DATA_STATE_LABELS: Record<DataState, string> = {
  fresh: 'Fresh',
  stale: 'Stale',
  unavailable: 'Unavailable',
};

export const DEFINITION_STATE_LABELS: Record<DefinitionState, string> = {
  current: 'Current definition',
  older_version: 'Older definition',
};

export const RENDER_STATE_LABELS: Record<RenderState, string> = {
  supported: 'Renderable',
  unsupported: 'Unsupported payload',
};

export const DATA_STATE_REASON_LABELS: Record<DataStateReason, string> = {
  run_changed: 'a consumed run changed',
  catalogue_changed: 'the unit catalogue changed',
  context_changed: 'the study context changed',
  spec_changed: 'a response specification changed',
  run_archived: 'a consumed run was archived',
  experiment_archived: 'the study was archived',
  source_removed: 'a response this evidence pins was retired',
  citation_removed: 'the artifact a citation names was archived',
};

export const REQUEST_STATE_LABELS: Record<ArtifactRequestState, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

const NEUTRAL: StatusMeta = {
  label: '',
  textClass: 'text-status-neutral',
  bgClass: 'bg-status-neutral-bg',
  border: 'solid',
};
const CAUTION: StatusMeta = {
  label: '',
  textClass: 'text-warning',
  bgClass: 'bg-warning-bg',
  border: 'solid',
};
const BLOCKED: StatusMeta = {
  label: '',
  textClass: 'text-error',
  bgClass: 'bg-error-bg',
  border: 'solid',
};
const GOOD: StatusMeta = {
  label: '',
  textClass: 'text-success',
  bgClass: 'bg-success-bg',
  border: 'solid',
};

export function freshnessReasons(freshness: ArtifactFreshness): string {
  if (freshness.reasons.length === 0) return '';
  return freshness.reasons.map((reason) => DATA_STATE_REASON_LABELS[reason]).join(', ');
}

/** One badge per axis; the label carries the meaning so the colour is never the only signal. */
export function freshnessBadges(freshness: ArtifactFreshness): { meta: StatusMeta; title: string }[] {
  const reasons = freshnessReasons(freshness);
  return [
    {
      meta: {
        ...(freshness.data_state === 'fresh'
          ? GOOD
          : freshness.data_state === 'stale'
            ? CAUTION
            : BLOCKED),
        label: DATA_STATE_LABELS[freshness.data_state],
      },
      title: reasons ? `${DATA_STATE_LABELS[freshness.data_state]}: ${reasons}` : DATA_STATE_LABELS[freshness.data_state],
    },
    {
      meta: {
        ...(freshness.definition_state === 'current' ? NEUTRAL : CAUTION),
        label: DEFINITION_STATE_LABELS[freshness.definition_state],
      },
      title: DEFINITION_STATE_LABELS[freshness.definition_state],
    },
    {
      meta: {
        ...(freshness.render_state === 'supported' ? NEUTRAL : BLOCKED),
        label: RENDER_STATE_LABELS[freshness.render_state],
      },
      title: RENDER_STATE_LABELS[freshness.render_state],
    },
  ];
}

export function requestStateMeta(state: ArtifactRequestState): StatusMeta {
  const tone =
    state === 'succeeded'
      ? GOOD
      : state === 'failed'
        ? BLOCKED
        : state === 'cancelled'
          ? NEUTRAL
          : CAUTION;
  return { ...tone, label: REQUEST_STATE_LABELS[state] };
}
