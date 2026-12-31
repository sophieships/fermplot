import type { z } from 'zod';
import {
  type ArtifactSpec,
  ArtifactSpecSchema,
  type AuthoredKindName,
  type CompareCapture,
  type KpiStatistic,
  type NarrativeBlock,
  type NarrativeInline,
} from '@/lib/validation/artifacts.schema';
import type { Quality } from '@/lib/validation/common.schema';
import { MatrixControlsSchema } from '@/lib/validation/prepared-study.schema';
import {
  PREPARED_PAGE_DEFAULT,
  SERIES_DEFAULT_POINT_BUDGET,
} from '@/lib/validation/scientific-queries.schema';
import { type EventOccurrence, SERIES_REPRESENTATION } from '@/lib/validation/series.schema';
import type { TreatmentComparisonDefinition } from '@/lib/validation/treatment-comparison.schema';

/** `id` is the editor's own key. It never reaches the wire; it keeps a moved block's
 *  controls the same DOM nodes, so the keyboard stays on the block that moved.
 *  `text` and `items` hold the inline markup `inlineNodes` reads, so every node the
 *  narrative AST allows survives a load-and-save. */
export type NarrativeDraftBlock = { id: string } & (
  | { type: 'heading'; level: number; text: string }
  | { type: 'paragraph'; text: string }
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
  eventAnchorKind?: string;
  eventOccurrence?: EventOccurrence;
  phaseFilter: string;
  startHours: string;
  endHours: string;
  quality: Quality[];
  pointBudget: string;
  includeEvents: boolean;
  includePhases: boolean;
  compareCapture?: CompareCapture;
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
  matrixControls?: z.infer<typeof MatrixControlsSchema>;
}

export interface KpiDraft extends TableDraftFields {
  kind: 'kpi:v1';
  title: string;
  responseId: string;
  statistic: KpiStatistic;
  blockLabel: string;
  sampleRole: '' | 'treatment' | 'control';
  byTreatment: boolean;
}

export interface EffectsDraft {
  kind: 'effects:v1';
  title: string;
  experimentId: string;
  responseId: string;
}

/** Only the title is edited; the rest is what Compare had on screen when it was saved. */
export interface TreatmentComparisonDraft {
  kind: 'treatment_comparison:v1';
  title: string;
  definition: TreatmentComparisonDefinition;
}

/** Evidence a citation may name by title. */
export interface CitableEvidence {
  materializationId: string;
  title: string;
}

/** Evidence a narrative cites. `title` is null for a citation loaded from a saved
 *  definition, which records only the materialization. */
export interface CitedEvidence {
  materializationId: string;
  title: string | null;
}

/** Block markup names a citation by its 1-based position in `citations`. */
export interface MarkdownDraft {
  kind: 'markdown:v1';
  title: string;
  blocks: NarrativeDraftBlock[];
  citations: CitedEvidence[];
}

/** A draft whose definition is edited as fields. */
export type AuthoredDraft =
  | TimeseriesDraft
  | ResponseTableDraft
  | KpiDraft
  | MarkdownDraft
  | EffectsDraft;

export type ArtifactDraft = AuthoredDraft | TreatmentComparisonDraft;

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

export function emptyDraft(kind: AuthoredKindName): AuthoredDraft {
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
  if (kind === 'effects:v1') return { kind, title: '', experimentId: '', responseId: '' };
  if (kind === 'kpi:v1') {
    return {
      kind,
      title: '',
      ...emptyTable,
      responseId: '',
      statistic: 'mean',
      blockLabel: '',
      sampleRole: '',
      byTreatment: false,
    };
  }
  return {
    kind,
    title: '',
    blocks: [{ id: draftBlockId(), type: 'paragraph', text: '' }],
    citations: [],
  };
}

export function idList(value: string): string[] {
  return [
    ...new Set(
      value
        .split(/[\s,]+/)
        .map((entry) => entry.trim())
        .filter(Boolean)
    ),
  ];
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

const CITATION = /^\[((?:\\.|[^\]\\])*)\]\(cite:([1-9][0-9]*)\)/;

/** `lines`: a list item is one line of the items field, so its newlines are escaped too. */
type Markup = { lines?: boolean };

function escaped(value: string, { lines = false }: Markup): string {
  const marked = value.replace(/[\\*`[\]]/g, (char) => `\\${char}`);
  return lines ? marked.replace(/\n/g, '\\n') : marked;
}

function unescaped(value: string, { lines = false }: Markup): string {
  return value.replace(/\\(.)/g, (_, char: string) => (lines && char === 'n' ? '\n' : char));
}

/** The index of the next `token` that is not itself escaped, or -1. */
function unescapedIndex(markup: string, token: string, from: number): number {
  for (let index = from; index < markup.length; index += 1) {
    if (markup[index] === '\\') {
      index += 1;
      continue;
    }
    if (markup.startsWith(token, index)) return index;
  }
  return -1;
}

/** A code span as the author types it: the value verbatim between backtick fences one
 *  longer than its longest backtick run, padded with a space when the value starts or
 *  ends with a backtick or is wrapped in spaces, so the fence and padding read back off.
 *  A list item is one line, so there a newline in the value sits between two spans. */
function codeMarkup(value: string, { lines = false }: Markup): string {
  if (lines && value.includes('\n')) {
    return value
      .split('\n')
      .map((line) => (line === '' ? '' : codeMarkup(line, {})))
      .join('\\n');
  }
  const longest = Math.max(0, ...(value.match(/`+/g) ?? []).map((run) => run.length));
  const fence = '`'.repeat(longest + 1);
  const pad = /^`|`$/.test(value) || (/^ [^]* $/.test(value) && /[^ ]/.test(value));
  return pad ? `${fence} ${value} ${fence}` : `${fence}${value}${fence}`;
}

/** The code span opening at `index`, read as `codeMarkup` writes it: the content runs to
 *  the next backtick run at least as long as the opening one, and backslashes in it are
 *  text. Null when no run closes it or the span is empty. */
function codeSpan(markup: string, index: number): { value: string; end: number } | null {
  let open = index;
  while (markup[open] === '`') open += 1;
  const fence = open - index;
  for (let close = open; close < markup.length; close += 1) {
    if (markup[close] !== '`') continue;
    let run = close;
    while (markup[run] === '`') run += 1;
    if (run - close >= fence) {
      if (close === open) return null;
      const content = markup.slice(open, close);
      const padded = /^ [^]* $/.test(content) && /[^ ]/.test(content);
      return { value: padded ? content.slice(1, -1) : content, end: close + fence };
    }
    close = run - 1;
  }
  return null;
}

/** One inline node as the markup an author edits: `*emphasis*`, `**strong**`,
 *  `` `code` `` and `[label](cite:n)`. A citation not yet in `citations` is appended. */
function nodeMarkup(node: NarrativeInline, markup: Markup, citations: CitedEvidence[]): string {
  if (node.type === 'text') return escaped(node.value, markup);
  if (node.type === 'code') return codeMarkup(node.value, markup);
  if (node.type === 'emphasis') {
    const fence = node.strong ? '**' : '*';
    return `${fence}${escaped(node.value, markup)}${fence}`;
  }
  let position = citations.findIndex(
    (citation) => citation.materializationId === node.materialization_id
  );
  if (position === -1) {
    citations.push({ materializationId: node.materialization_id, title: null });
    position = citations.length - 1;
  }
  return `[${escaped(node.label ?? '', markup)}](cite:${position + 1})`;
}

export function inlineMarkup(
  nodes: readonly NarrativeInline[],
  citations: CitedEvidence[],
  markup: Markup = {}
): string {
  return nodes.map((node) => nodeMarkup(node, markup, citations)).join('');
}

/**
 * Read one edited line back as inline nodes. An unclosed fence, or a citation number with
 * no cited evidence behind it, is the text it looks like, so an author who types a lone
 * asterisk gets an asterisk rather than a refusal.
 */
export function inlineNodes(
  markup: string,
  citations: readonly CitedEvidence[],
  options: Markup = {}
): NarrativeInline[] {
  const nodes: NarrativeInline[] = [];
  let text = '';
  const flush = () => {
    if (text !== '') nodes.push({ type: 'text', value: text });
    text = '';
  };
  let index = 0;
  while (index < markup.length) {
    const char = markup[index];
    if (char === '\\' && index + 1 < markup.length) {
      text += unescaped(markup.slice(index, index + 2), options);
      index += 2;
      continue;
    }
    if (char === '`') {
      const code = codeSpan(markup, index);
      if (code) {
        flush();
        nodes.push({ type: 'code', value: code.value });
        index = code.end;
        continue;
      }
    }
    if (char === '*') {
      const fence = markup.startsWith('**', index) ? '**' : char;
      const close = unescapedIndex(markup, fence, index + fence.length);
      if (close > index + fence.length) {
        flush();
        const value = unescaped(markup.slice(index + fence.length, close), options);
        nodes.push({ type: 'emphasis', strong: fence === '**', value });
        index = close + fence.length;
        continue;
      }
    }
    if (char === '[') {
      const cite = CITATION.exec(markup.slice(index));
      const cited = cite ? citations[Number(cite[2]) - 1] : undefined;
      if (cite && cited) {
        flush();
        const label = unescaped(cite[1], options);
        nodes.push({
          type: 'citation',
          materialization_id: cited.materializationId,
          label: label === '' ? null : label,
        });
        index += cite[0].length;
        continue;
      }
    }
    text += char;
    index += 1;
  }
  flush();
  return nodes;
}

/** Cite `evidence` from the block an author is editing: the draft's citations afterwards,
 *  and the markup to insert. */
export function citeEvidence(
  citations: readonly CitedEvidence[],
  evidence: CitableEvidence,
  label: string
): { citations: CitedEvidence[]; markup: string } {
  const known = citations.some(
    (citation) => citation.materializationId === evidence.materializationId
  );
  const next = known
    ? citations.map((citation) =>
        citation.materializationId === evidence.materializationId
          ? { ...citation, title: evidence.title }
          : citation
      )
    : [...citations, { ...evidence }];
  const markup = nodeMarkup(
    {
      type: 'citation',
      materialization_id: evidence.materializationId,
      label: label || null,
    },
    {},
    next
  );
  return { citations: next, markup };
}

export function narrativeBlocks(
  blocks: readonly NarrativeDraftBlock[],
  citations: readonly CitedEvidence[]
): NarrativeBlock[] {
  return blocks.map((block) => {
    if (block.type === 'heading') {
      return {
        type: 'heading',
        level: block.level,
        content: inlineNodes(block.text, citations),
      };
    }
    if (block.type === 'list') {
      return {
        type: 'list',
        ordered: block.ordered,
        items: block.items
          .split('\n')
          .filter((item) => item.trim() !== '')
          .map((item) => inlineNodes(item, citations, { lines: true })),
      };
    }
    return { type: 'paragraph', content: inlineNodes(block.text, citations) };
  }) as NarrativeBlock[];
}

export function citedInOrder(
  blocks: readonly NarrativeBlock[]
): { materializationId: string; label: string | null }[] {
  const cited = new Map<string, string | null>();
  const visit = (nodes: readonly NarrativeInline[]) => {
    for (const node of nodes) {
      if (node.type === 'citation' && !cited.has(node.materialization_id)) {
        cited.set(node.materialization_id, node.label ?? null);
      }
    }
  };
  for (const block of blocks) {
    if (block.type === 'list') block.items.forEach(visit);
    else visit(block.content);
  }
  return [...cited].map(([materializationId, label]) => ({ materializationId, label }));
}

const HEADING_LINE = /^ {0,3}(#{1,4})[ \t]+(\S.*?)(?:[ \t]+#+)?$/;
const LIST_LINE = /^ {0,3}(?:([-*+])|[0-9]{1,9}[.)])[ \t]+(\S.*)$/;

export function markdownDraftBlocks(source: string): NarrativeDraftBlock[] {
  const blocks: NarrativeDraftBlock[] = [];
  let paragraph: string[] | null = null;
  let list: { ordered: boolean; items: string[] } | null = null;
  const close = () => {
    if (paragraph)
      blocks.push({
        id: draftBlockId(),
        type: 'paragraph',
        text: paragraph.join('\n'),
      });
    if (list) {
      blocks.push({
        id: draftBlockId(),
        type: 'list',
        ordered: list.ordered,
        items: list.items.join('\n'),
      });
    }
    paragraph = null;
    list = null;
  };
  for (const raw of source.split(/\r?\n/)) {
    const line = raw.trimEnd();
    if (line.trim() === '') {
      close();
      continue;
    }
    const heading = HEADING_LINE.exec(line);
    if (heading) {
      close();
      blocks.push({
        id: draftBlockId(),
        type: 'heading',
        level: heading[1].length,
        text: heading[2],
      });
      continue;
    }
    const item = LIST_LINE.exec(line);
    if (item) {
      const ordered = item[1] === undefined;
      if (paragraph || (list && list.ordered !== ordered)) close();
      list ??= { ordered, items: [] };
      list.items.push(item[2]);
      continue;
    }
    if (list) {
      const last = list.items.length - 1;
      list.items[last] = `${list.items[last]} ${line.trim()}`;
      continue;
    }
    paragraph ??= [];
    paragraph.push(line);
  }
  close();
  return blocks;
}

function plainText(nodes: readonly NarrativeInline[]): string {
  return nodes
    .map((node) => (node.type === 'citation' ? '' : node.value))
    .join('')
    .replace(/\s+/g, ' ')
    .trim();
}

const DERIVED_TITLE_MAX = 80;

export function narrativeTitle(blocks: readonly NarrativeBlock[]): string {
  const first = blocks.find((block) => block.type === 'heading') ?? blocks[0];
  if (!first) return '';
  const text = plainText(first.type === 'list' ? first.items[0] : first.content);
  const chars = Array.from(text);
  return chars.length > DERIVED_TITLE_MAX
    ? `${chars
        .slice(0, DERIVED_TITLE_MAX - 1)
        .join('')
        .trimEnd()}…`
    : text;
}

/** The wire body a draft means, before the closed schema is asked whether it is legal. */
export function draftBody(draft: ArtifactDraft): unknown {
  if (draft.kind === 'timeseries:v1') {
    return {
      kind: draft.kind,
      title: draft.title.trim(),
      ...(draft.compareCapture && { compare_capture: draft.compareCapture }),
      query: {
        kind: 'series',
        series_representation: SERIES_REPRESENTATION,
        run_ids: idList(draft.runIds),
        metric_ids: optionalIds(draft.metricIds),
        acquisition_ids: optionalIds(draft.acquisitionIds),
        alignment: draft.alignment,
        event_anchor: optionalText(draft.eventAnchor),
        event_anchor_kind: draft.eventAnchorKind,
        occurrence: draft.eventOccurrence,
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
    return {
      kind: draft.kind,
      title: draft.title.trim(),
      query: { ...tableQuery(draft), ...draft.matrixControls },
    };
  }
  if (draft.kind === 'effects:v1') {
    return {
      kind: draft.kind,
      title: draft.title.trim(),
      experiment_id: draft.experimentId,
      response_id: draft.responseId,
    };
  }
  if (draft.kind === 'treatment_comparison:v1') {
    return { kind: draft.kind, title: draft.title.trim(), ...draft.definition };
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
      ...(draft.byTreatment && { by_treatment: true }),
    };
  }
  return {
    kind: draft.kind,
    title: draft.title.trim(),
    blocks: narrativeBlocks(draft.blocks, draft.citations),
  };
}

export type DraftResult = { valid: true; spec: ArtifactSpec } | { valid: false; errors: string[] };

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

export function joinIds(ids: readonly string[] | null): string {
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
      eventAnchorKind: query.event_anchor_kind ?? undefined,
      eventOccurrence: query.occurrence ?? undefined,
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
    return {
      kind: spec.kind,
      title: spec.title,
      ...tableDraft(spec.query),
      matrixControls: MatrixControlsSchema.parse(spec.query),
    };
  }
  if (spec.kind === 'effects:v1') {
    return {
      kind: spec.kind,
      title: spec.title,
      experimentId: spec.experiment_id,
      responseId: spec.response_id,
    };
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
      byTreatment: spec.by_treatment ?? false,
    };
  }
  if (spec.kind === 'treatment_comparison:v1') {
    const { request, display, capture } = spec;
    return { kind: spec.kind, title: spec.title, definition: { request, display, capture } };
  }
  const citations: CitedEvidence[] = [];
  const blocks = spec.blocks.map((block): NarrativeDraftBlock => {
    const id = draftBlockId();
    if (block.type === 'heading') {
      return {
        id,
        type: 'heading',
        level: block.level,
        text: inlineMarkup(block.content, citations),
      };
    }
    if (block.type === 'list') {
      return {
        id,
        type: 'list',
        ordered: block.ordered,
        items: block.items.map((item) => inlineMarkup(item, citations, { lines: true })).join('\n'),
      };
    }
    return {
      id,
      type: 'paragraph',
      text: inlineMarkup(block.content, citations),
    };
  });
  return { kind: spec.kind, title: spec.title, blocks, citations };
}
