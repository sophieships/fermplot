import type { z } from 'zod';
import { SERIES_REPRESENTATION } from '@/lib/validation/series.schema';
import type { Quality } from '@/lib/validation/common.schema';
import {
  ArtifactSpecSchema,
  type ArtifactKindName,
  type ArtifactSpec,
  type KpiStatistic,
  type NarrativeBlock,
  type NarrativeInline,
} from '@/lib/validation/artifacts.schema';
import {
  PREPARED_PAGE_DEFAULT,
  SERIES_DEFAULT_POINT_BUDGET,
} from '@/lib/validation/scientific-queries.schema';

/** `id` is the editor's own key. It never reaches the wire; it keeps a moved block's
 *  controls the same DOM nodes, so the keyboard stays on the block that moved. */
export type NarrativeDraftBlock = { id: string } & (
  | { type: 'heading'; level: number; text: string }
  | { type: 'paragraph'; text: string; citationId: string; citationLabel: string }
  | { type: 'list'; ordered: boolean; items: string }
);

export function draftBlockId(): string {
  return crypto.randomUUID();
}

export interface TimeseriesDraft {
  kind: 'timeseries:v1';
  title: string;
  runIds: string;
  metricIds: string;
  acquisitionIds: string;
  alignment: 'relative' | 'absolute';
  eventAnchor: string;
  phaseFilter: string;
  startHours: string;
  endHours: string;
  quality: Quality[];
  pointBudget: string;
  includeEvents: boolean;
  includePhases: boolean;
}

export interface TableDraftFields {
  experimentId: string;
  responseIds: string;
  runIds: string;
  referenceRunIds: string;
  limit: string;
  offset: string;
  sortResponseId: string;
  direction: 'asc' | 'desc';
}

export interface ResponseTableDraft extends TableDraftFields {
  kind: 'response_table:v1';
  title: string;
}

export interface KpiDraft extends TableDraftFields {
  kind: 'kpi:v1';
  title: string;
  responseId: string;
  statistic: KpiStatistic;
  blockLabel: string;
  sampleRole: '' | 'treatment' | 'control';
}

export interface MarkdownDraft {
  kind: 'markdown:v1';
  title: string;
  blocks: NarrativeDraftBlock[];
}

export type ArtifactDraft = TimeseriesDraft | ResponseTableDraft | KpiDraft | MarkdownDraft;

const emptyTable: TableDraftFields = {
  experimentId: '',
  responseIds: '',
  runIds: '',
  referenceRunIds: '',
  limit: String(PREPARED_PAGE_DEFAULT),
  offset: '0',
  sortResponseId: '',
  direction: 'asc',
};

export function emptyDraft(kind: ArtifactKindName): ArtifactDraft {
  if (kind === 'timeseries:v1') {
    return {
      kind,
      title: '',
      runIds: '',
      metricIds: '',
      acquisitionIds: '',
      alignment: 'relative',
      eventAnchor: '',
      phaseFilter: '',
      startHours: '',
      endHours: '',
      quality: ['good', 'suspect'],
      pointBudget: String(SERIES_DEFAULT_POINT_BUDGET),
      includeEvents: false,
      includePhases: false,
    };
  }
  if (kind === 'response_table:v1') return { kind, title: '', ...emptyTable };
  if (kind === 'kpi:v1') {
    return {
      kind,
      title: '',
      ...emptyTable,
      responseId: '',
      statistic: 'mean',
      blockLabel: '',
      sampleRole: '',
    };
  }
  return {
    kind,
    title: '',
    blocks: [
      { id: draftBlockId(), type: 'paragraph', text: '', citationId: '', citationLabel: '' },
    ],
  };
}

export function idList(value: string): string[] {
  return [...new Set(value.split(/[\s,]+/).map((entry) => entry.trim()).filter(Boolean))];
}

function optionalIds(value: string): string[] | null {
  const ids = idList(value);
  return ids.length > 0 ? ids : null;
}

function optionalNumber(value: string): number | null {
  const trimmed = value.trim();
  return trimmed === '' ? null : Number(trimmed);
}

function optionalText(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

function tableQuery(draft: TableDraftFields) {
  return {
    kind: 'table' as const,
    experiment_id: draft.experimentId.trim(),
    response_ids: optionalIds(draft.responseIds),
    run_ids: optionalIds(draft.runIds),
    reference_run_ids: idList(draft.referenceRunIds),
    limit: Number(draft.limit),
    offset: Number(draft.offset),
    sort_response_id: optionalText(draft.sortResponseId),
    direction: draft.direction,
  };
}

function narrativeBlocks(blocks: readonly NarrativeDraftBlock[]): NarrativeBlock[] {
  return blocks.map((block) => {
    if (block.type === 'heading') {
      return { type: 'heading', level: block.level, content: [{ type: 'text', value: block.text }] };
    }
    if (block.type === 'list') {
      return {
        type: 'list',
        ordered: block.ordered,
        items: block.items
          .split('\n')
          .map((item) => item.trim())
          .filter(Boolean)
          .map((item) => [{ type: 'text', value: item }]),
      };
    }
    const citation = block.citationId.trim();
    return {
      type: 'paragraph',
      content: [
        { type: 'text', value: block.text },
        ...(citation
          ? [
              {
                type: 'citation' as const,
                materialization_id: citation,
                label: optionalText(block.citationLabel),
              },
            ]
          : []),
      ],
    };
  }) as NarrativeBlock[];
}

/** The wire body a draft means, before the closed schema is asked whether it is legal. */
export function draftBody(draft: ArtifactDraft): unknown {
  if (draft.kind === 'timeseries:v1') {
    return {
      kind: draft.kind,
      title: draft.title.trim(),
      query: {
        kind: 'series',
        series_representation: SERIES_REPRESENTATION,
        run_ids: idList(draft.runIds),
        metric_ids: optionalIds(draft.metricIds),
        acquisition_ids: optionalIds(draft.acquisitionIds),
        alignment: draft.alignment,
        event_anchor: optionalText(draft.eventAnchor),
        phase_filter: optionalText(draft.phaseFilter),
        start_hours: optionalNumber(draft.startHours),
        end_hours: optionalNumber(draft.endHours),
        quality: draft.quality.length > 0 ? draft.quality : null,
        point_budget: Number(draft.pointBudget),
        include_events: draft.includeEvents,
        include_phases: draft.includePhases,
      },
    };
  }
  if (draft.kind === 'response_table:v1') {
    return { kind: draft.kind, title: draft.title.trim(), query: tableQuery(draft) };
  }
  if (draft.kind === 'kpi:v1') {
    return {
      kind: draft.kind,
      title: draft.title.trim(),
      query: tableQuery(draft),
      response_id: draft.responseId.trim(),
      statistic: draft.statistic,
      block_label: optionalText(draft.blockLabel),
      sample_role: draft.sampleRole === '' ? null : draft.sampleRole,
    };
  }
  return {
    kind: draft.kind,
    title: draft.title.trim(),
    blocks: narrativeBlocks(draft.blocks),
  };
}

export type DraftResult =
  | { valid: true; spec: ArtifactSpec }
  | { valid: false; errors: string[] };

function issueMessage(issue: z.ZodIssue): string {
  const path = issue.path.filter((part) => part !== 'query').join('.');
  return path ? `${path}: ${issue.message}` : issue.message;
}

/**
 * A draft becomes a specification only if the closed schema accepts it. The form never
 * sends a shape the server would refuse, and never quietly drops a field to make one fit.
 */
export function buildArtifactSpec(draft: ArtifactDraft): DraftResult {
  const parsed = ArtifactSpecSchema.safeParse(draftBody(draft));
  if (parsed.success) return { valid: true, spec: parsed.data };
  return { valid: false, errors: parsed.error.issues.map(issueMessage) };
}

function joinIds(ids: readonly string[] | null): string {
  return ids === null ? '' : ids.join('\n');
}

function tableDraft(query: {
  experiment_id: string;
  response_ids: string[] | null;
  run_ids: string[] | null;
  reference_run_ids: string[];
  limit: number;
  offset: number;
  sort_response_id: string | null;
  direction: 'asc' | 'desc';
}): TableDraftFields {
  return {
    experimentId: query.experiment_id,
    responseIds: joinIds(query.response_ids),
    runIds: joinIds(query.run_ids),
    referenceRunIds: joinIds(query.reference_run_ids),
    limit: String(query.limit),
    offset: String(query.offset),
    sortResponseId: query.sort_response_id ?? '',
    direction: query.direction,
  };
}

function inlineText(nodes: readonly NarrativeInline[]): string {
  return nodes.map((node) => (node.type === 'citation' ? '' : node.value)).join('');
}

function inlineCitation(nodes: readonly NarrativeInline[]) {
  return nodes.find((node) => node.type === 'citation');
}

/** Load a saved definition back into the form that produced it. */
export function specToDraft(spec: ArtifactSpec): ArtifactDraft {
  if (spec.kind === 'timeseries:v1') {
    const query = spec.query;
    return {
      kind: spec.kind,
      title: spec.title,
      runIds: joinIds(query.run_ids),
      metricIds: joinIds(query.metric_ids),
      acquisitionIds: joinIds(query.acquisition_ids),
      alignment: query.alignment,
      eventAnchor: query.event_anchor ?? '',
      phaseFilter: query.phase_filter ?? '',
      startHours: query.start_hours === null ? '' : String(query.start_hours),
      endHours: query.end_hours === null ? '' : String(query.end_hours),
      quality: query.quality ?? [],
      pointBudget: String(query.point_budget),
      includeEvents: query.include_events,
      includePhases: query.include_phases,
    };
  }
  if (spec.kind === 'response_table:v1') {
    return { kind: spec.kind, title: spec.title, ...tableDraft(spec.query) };
  }
  if (spec.kind === 'kpi:v1') {
    return {
      kind: spec.kind,
      title: spec.title,
      ...tableDraft(spec.query),
      responseId: spec.response_id,
      statistic: spec.statistic,
      blockLabel: spec.block_label ?? '',
      sampleRole: spec.sample_role ?? '',
    };
  }
  return {
    kind: spec.kind,
    title: spec.title,
    blocks: spec.blocks.map((block): NarrativeDraftBlock => {
      const id = draftBlockId();
      if (block.type === 'heading') {
        return { id, type: 'heading', level: block.level, text: inlineText(block.content) };
      }
      if (block.type === 'list') {
        return {
          id,
          type: 'list',
          ordered: block.ordered,
          items: block.items.map((item) => inlineText(item)).join('\n'),
        };
      }
      const citation = inlineCitation(block.content);
      return {
        id,
        type: 'paragraph',
        text: inlineText(block.content),
        citationId: citation?.type === 'citation' ? citation.materialization_id : '',
        citationLabel: citation?.type === 'citation' ? (citation.label ?? '') : '',
      };
    }),
  };
}
