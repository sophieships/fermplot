import {
  DATA_STATE_LABELS,
  DATA_STATE_REASON_LABELS,
  freshnessReasons,
} from '@/features/artifacts/lib/artifact-display';
import { pinsDisagree } from '@/features/boards/lib/board-document';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { BoardDetail } from '@/lib/api/endpoints/boards';
import { distinctFileSizes, formatCount } from '@/lib/format-number';
import {
  type ArtifactPayload,
  ArtifactPayloadSchema,
  kpiHasResult,
} from '@/lib/validation/artifacts.schema';
import {
  CHART_PANEL_MAX,
  PAYLOAD_BYTES_MAX,
  RETAINED_POINT_MAX,
  type ReportPublishRequest,
} from '@/lib/validation/reports.schema';

export type SharedInput = 'run' | 'study' | 'response' | 'catalogue' | 'analysis_plan';

const SHARED_INPUT_WORDS: Record<SharedInput, string> = {
  run: 'a run',
  study: 'an experiment',
  response: 'a response specification',
  catalogue: 'the unit catalog',
  analysis_plan: 'an analysis plan',
};

/** Per item, the kinds of shared input it consumes at a different revision than another item. */
export function coherenceByItem(
  materializations: readonly ArtifactMaterializationRead[]
): SharedInput[][] {
  const observations = new Map<string, { kind: SharedInput; versions: Map<string, Set<number>> }>();
  function record(kind: SharedInput, id: string, revision: unknown, index: number) {
    const identity = `${kind}:${id}`;
    const seen = observations.get(identity) ?? { kind, versions: new Map<string, Set<number>>() };
    const value = String(revision);
    const indices = seen.versions.get(value) ?? new Set<number>();
    indices.add(index);
    seen.versions.set(value, indices);
    observations.set(identity, seen);
  }
  materializations.forEach((materialization, index) => {
    for (const edge of materialization.input_manifest.dependencies) {
      if (edge.edge_kind === 'run' || edge.edge_kind === 'response_result')
        record('run', String(edge.run_id), edge.data_revision, index);
      if (edge.edge_kind === 'experiment')
        record('study', String(edge.experiment_id), edge.context_revision, index);
      if (edge.edge_kind === 'response_result')
        record('response', String(edge.response_id), edge.spec_version_id, index);
      if (edge.edge_kind === 'effects_capture')
        record(
          'analysis_plan',
          String(edge.experiment_id),
          materialization.payload.analysis_plan_revision,
          index
        );
      if (edge.catalogue_epoch !== null) record('catalogue', '', edge.catalogue_epoch, index);
    }
  });
  const conflicts = materializations.map(() => new Set<SharedInput>());
  for (const { kind, versions } of observations.values()) {
    if (versions.size > 1)
      for (const indices of versions.values())
        for (const index of indices) conflicts[index].add(kind);
  }
  return conflicts.map((kinds) => [...kinds]);
}

export interface PublicationProblem {
  blocks: boolean;
  /** One problem of the whole board, listed under every item it involves and counted once. */
  shared?: boolean;
  text: string;
}

function isEmpty(payload: ArtifactPayload): boolean {
  if (payload.kind === 'timeseries:v1')
    return payload.series.length === 0 || payload.retained_point_count === 0;
  if (payload.kind === 'kpi:v1')
    return !kpiHasResult(payload) || payload.eligible_count === 0 || !payload.contributors.length;
  if (payload.kind === 'treatment_comparison:v1')
    return !payload.treatment_series.some(
      ({ panel_id, mean }) =>
        payload.display.panel_ids.includes(panel_id) && mean.some((value) => value !== null)
    );
  return false;
}

/** The budget the whole board exceeds, in the words the dialog shows. */
export function sizeProblem(materials: readonly ArtifactMaterializationRead[]): string | null {
  let panels = 0;
  let points = 0;
  let bytes = 0;
  for (const materialization of materials) {
    bytes += materialization.payload_bytes;
    const payload = ArtifactPayloadSchema.safeParse(materialization.payload);
    if (!payload.success) continue;
    if (payload.data.kind === 'treatment_comparison:v1') {
      panels += payload.data.display.panel_ids.length;
      points += payload.data.retained_point_count;
    }
    if (payload.data.kind === 'timeseries:v1') {
      panels += new Set(
        payload.data.series.map((series) => `${series.variable_name} ${series.unit}`)
      ).size;
      points += payload.data.retained_point_count;
    }
  }
  if (panels > CHART_PANEL_MAX)
    return `These items draw ${panels} charts; a published report holds ${CHART_PANEL_MAX}. Remove an item before publishing.`;
  if (points > RETAINED_POINT_MAX)
    return `These items hold ${formatCount(points)} points; a published report holds ${formatCount(RETAINED_POINT_MAX)}. Remove an item before publishing.`;
  if (bytes > PAYLOAD_BYTES_MAX) {
    const [size, allowed] = distinctFileSizes(bytes, PAYLOAD_BYTES_MAX);
    return `These items hold ${size} of data; a published report holds ${allowed}. Remove an item before publishing.`;
  }
  return null;
}

/** What a publisher has to know about one item, in the words the dialog shows. */
export function itemProblems(
  item: BoardDetail['items'][number],
  materialization: ArtifactMaterializationRead,
  conflicts: readonly SharedInput[],
  titles: ReadonlyMap<string, string>
): PublicationProblem[] {
  const problems: PublicationProblem[] = [];
  const payload = ArtifactPayloadSchema.safeParse(materialization.payload);
  const { freshness } = materialization;
  if (
    !Object.hasOwn(DATA_STATE_LABELS, freshness.data_state) ||
    freshness.reasons.some((reason) => !Object.hasOwn(DATA_STATE_REASON_LABELS, reason))
  ) {
    problems.push({ blocks: true, text: 'Freshness unknown' });
  }
  const reasons = freshnessReasons(freshness);
  const because = reasons ? `: ${reasons}` : '';
  if (freshness.data_state === 'stale')
    problems.push({ blocks: true, text: `Data has changed since this item was saved${because}.` });
  if (freshness.data_state === 'unavailable')
    problems.push({
      blocks: true,
      text: `The data behind this item is no longer available${because}.`,
    });
  if (freshness.definition_state === 'older_version')
    problems.push({ blocks: true, text: 'This item was saved from an older definition.' });
  if (freshness.render_state === 'unsupported')
    problems.push({ blocks: true, text: 'This version of fermPlot cannot display this item.' });
  if (payload.success && isEmpty(payload.data))
    problems.push({ blocks: true, text: 'This item has no data to show.' });
  if (conflicts.length)
    problems.push({
      blocks: true,
      shared: true,
      text: `Uses a different revision of ${conflicts
        .map((kind) => SHARED_INPUT_WORDS[kind])
        .join(', ')} than another item on this board.`,
    });
  const unverified = materialization.input_manifest.dependencies.filter(
    (edge) => edge.edge_kind === 'data_source' && edge.source_sha256 === null
  ).length;
  if (unverified)
    problems.push({
      blocks: true,
      text:
        unverified === 1
          ? '1 source file has no checksum, so it cannot be verified.'
          : `${unverified} source files have no checksum, so they cannot be verified.`,
    });
  for (const citation of item.citations)
    if (citation.state === 'older')
      problems.push({
        blocks: true,
        text: `Cites an older version of ${titles.get(citation.evidence_item_key)!}. Rebind the citations on the board before publishing.`,
      });
  if (
    payload.success &&
    payload.data.kind === 'markdown:v1' &&
    pinsDisagree(item.citations, payload.data.citations)
  )
    problems.push({
      blocks: true,
      text: 'The saved text cites other evidence than this board records. Rebind the citations on the board before publishing.',
    });
  if (item.kind === 'markdown:v1' && item.citations.length === 0)
    problems.push({ blocks: false, text: 'Cites no evidence.' });
  for (const warning of materialization.warnings)
    problems.push({ blocks: false, text: warning.message });
  return problems;
}

/** What an item's source files are, in one line, or nothing when it has none. */
export function sourceSummary(materialization: ArtifactMaterializationRead): string | null {
  const sources = materialization.input_manifest.dependencies.filter(
    (edge) => edge.edge_kind === 'data_source'
  );
  if (!sources.length) return null;
  const unverified = sources.filter((edge) => edge.source_sha256 === null).length;
  if (unverified)
    return sources.length === 1
      ? '1 source file, without a checksum.'
      : `${sources.length} source files, ${unverified} without a checksum.`;
  return sources.length === 1
    ? '1 source file, with a verified checksum.'
    : `${sources.length} source files, all with verified checksums.`;
}

export function publicationRequest(
  board: BoardDetail,
  materials: readonly ArtifactMaterializationRead[]
): ReportPublishRequest {
  return {
    title: board.board.title,
    items: board.items.map((item, index) => ({
      item_key: item.item_key,
      artifact_id: item.artifact_id,
      version_id: materials[index].version_id,
      materialization_id: item.materialization_id,
      caption: item.caption,
      citations: item.citations.map(({ evidence_item_key, materialization_id }) => ({
        evidence_item_key,
        materialization_id,
      })),
    })),
    acknowledgements: { narrative: true, sources_and_quality: true, warnings: true, pins: true },
  };
}
