import { z } from 'zod';
import { isAPIError } from '@/lib/api/errors';
import type { StatusMeta } from '@/lib/status';
import type {
  Authorship,
  BoardItemBinding,
  BoardItemOrigin,
  BoardMode,
  CitationState,
} from '@/lib/validation/boards.schema';
import type { TemplateSlotType } from '@/lib/validation/artifact-templates.schema';

export const MODE_LABELS: Record<BoardMode, string> = {
  grid: 'Grid',
  document: 'Document',
};

export const MODE_DESCRIPTIONS: Record<BoardMode, string> = {
  grid: 'Items sit side by side across twelve columns.',
  document: 'Items read top to bottom in one column.',
};

export const BINDING_LABELS: Record<BoardItemBinding, string> = {
  current: 'Follows the artifact',
  pinned: 'Pinned evidence',
};

export const BINDING_DESCRIPTIONS: Record<BoardItemBinding, string> = {
  current:
    'This item shows whatever the artifact currently holds, so a refresh or a new version moves it.',
  pinned: 'This item shows exactly one materialization and never moves.',
};

export const ORIGIN_LABELS: Record<BoardItemOrigin, string> = {
  manual: 'Placed by hand',
  template: 'From a template',
  detached: 'Detached from its template',
};

export const AUTHORSHIP_LABELS: Record<Authorship, string> = {
  human: 'Written by a person',
  agent: 'Written by an agent',
};

export const CITATION_STATE_LABELS: Record<CitationState, string> = {
  current: 'Cites current evidence',
  older: 'Cites older evidence',
};

export const SLOT_LABELS: Record<TemplateSlotType, string> = {
  run_ids: 'Runs',
  acquisition_ids: 'Acquisitions',
  metric_id: 'Metric',
  experiment_id: 'Study',
  response_id: 'Response',
  title: 'Board title',
  text: 'Narrative',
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

export function citationStateMeta(state: CitationState): StatusMeta {
  return { ...(state === 'current' ? NEUTRAL : CAUTION), label: CITATION_STATE_LABELS[state] };
}

export function bindingMeta(binding: BoardItemBinding): StatusMeta {
  return { ...NEUTRAL, label: BINDING_LABELS[binding] };
}

const BOARD_REFUSALS: Record<string, string> = {
  board_archived: 'This board is archived. Its items stay readable, but it takes no edits.',
  board_already_archived: 'This board is already archived.',
  board_item_evidence_missing:
    'One placed artifact has no saved evidence yet, so it cannot be shown on a board. Prepare it first.',
  board_citation_evidence_unknown:
    'A narrative cites an item that is not on this board. Remove the citation or place the evidence it names.',
  board_citation_not_evidence: 'A narrative cites another narrative. Only evidence can be cited.',
  board_citation_evidence_mismatch:
    'A narrative citation names evidence that belongs to another artifact than the item it cites.',
  board_citation_mismatch:
    'The citation pins on this board disagree with the ones frozen into the narrative’s own saved evidence. Rebind the narrative before saving.',
  board_citations_not_narrative: 'Only a narrative item can hold citations.',
  board_narrative_unsupported:
    'This narrative’s saved payload cannot be read by this build, so its citations cannot be checked.',
  board_item_not_from_template: 'This item was placed by hand; there is no template to detach it from.',
  inputs_changed:
    'The inputs changed while this command was being prepared. Nothing was saved. Read the current state and run it again.',
  command_busy: 'Another command on this board is still running. Try again in a moment.',
  idempotency_key_mismatch:
    'This idempotency key was already used for a different request. Start the command again.',
  not_found: 'This board is no longer visible in this workspace.',
};

const BUDGET_LIMIT_LABELS: Record<string, string> = {
  retained_points: 'retained points',
  discovered_series: 'discovered series',
  payload_bytes: 'payload bytes',
};

const RefusalSchema = z.object({
  detail: z.object({
    code: z.string(),
    slots: z.array(z.string()).optional(),
    slot: z.string().optional(),
    allowed: z.union([z.number(), z.string()]).optional(),
    limit: z.string().optional(),
    requested: z.number().optional(),
    item_key: z.string().optional(),
  }),
});

type Refusal = z.infer<typeof RefusalSchema>['detail'];

function templateMessage(detail: Refusal): string | null {
  if (detail.code === 'template_budget_exceeded') {
    const name = detail.limit ? (BUDGET_LIMIT_LABELS[detail.limit] ?? detail.limit) : 'aggregate';
    return `The whole template was refused by the aggregate ${name} budget: ${detail.requested} requested against an allowance of ${detail.allowed}. Nothing was prepared and nothing was saved.`;
  }
  if (detail.code === 'template_binding_incomplete') {
    return `This template still needs ${(detail.slots ?? []).join(', ')}. Nothing was prepared.`;
  }
  if (detail.code === 'template_slot_unknown') {
    return `This template does not declare ${(detail.slots ?? []).join(', ')}. Nothing was prepared.`;
  }
  if (detail.code === 'template_slot_too_small') {
    return `${detail.slot} needs at least ${detail.allowed} entries. Nothing was prepared.`;
  }
  if (detail.code === 'template_slot_too_large') {
    return `${detail.slot} takes at most ${detail.allowed} entries. Nothing was prepared.`;
  }
  if (detail.code === 'template_binding_invalid') {
    return `The bound values do not make a valid definition for the ${detail.item_key} item. Nothing was prepared.`;
  }
  return null;
}

/**
 * The refusal a board or template command reported, in the reader's words. An
 * unrecognised refusal still says nothing was written, which is what the command
 * machinery guarantees.
 */
export function refusalMessage(failure: unknown, fallback: string, notFound?: string): string {
  if (!isAPIError(failure)) return fallback;
  if (failure.status === 404) return notFound ?? BOARD_REFUSALS.not_found;
  const parsed = RefusalSchema.safeParse(failure.body);
  if (!parsed.success) return fallback;
  return templateMessage(parsed.data.detail) ?? BOARD_REFUSALS[parsed.data.detail.code] ?? fallback;
}
