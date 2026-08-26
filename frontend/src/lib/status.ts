import { RunStatus } from '@/features/runs/types';
import type { Quality } from '@/lib/validation/common.schema';

/**
 * How one state paints itself: the Hybrid Instrument token classes plus the human label.
 *
 * `textClass`/`bgClass` name tokens, never a raw Tailwind palette colour — the whole point
 * of this module is that "what colour is failed?" has exactly one answer, and that answer
 * moves when the theme moves.
 */
export interface StatusMeta {
  label: string;
  textClass: string;
  bgClass: string;
  /** `dashed` marks a state that is not yet a real record — only `draft` is. */
  border: 'dashed' | 'solid';
}

/**
 * Every run status, in lifecycle order.
 *
 * `satisfies Record<RunStatus, StatusMeta>` is the exhaustiveness check: adding a member to
 * `RunStatus` without a row here is a type error, which is what the two divergent copies
 * this module replaces never had — one of them silently dropped `pending` to grey.
 */
export const RUN_STATUS_META = {
  [RunStatus.DRAFT]: {
    label: 'Draft',
    textClass: 'text-status-neutral',
    bgClass: 'bg-status-neutral-bg',
    border: 'dashed',
  },
  [RunStatus.PENDING]: {
    label: 'Pending',
    textClass: 'text-warning',
    bgClass: 'bg-warning-bg',
    border: 'solid',
  },
  [RunStatus.RUNNING]: {
    label: 'Running',
    textClass: 'text-status-running',
    bgClass: 'bg-status-running-bg',
    border: 'solid',
  },
  [RunStatus.COMPLETED]: {
    label: 'Completed',
    textClass: 'text-success',
    bgClass: 'bg-success-bg',
    border: 'solid',
  },
  [RunStatus.FAILED]: {
    label: 'Failed',
    textClass: 'text-error',
    bgClass: 'bg-error-bg',
    border: 'solid',
  },
  // Brick, deliberately not --event orange: an aborted run is a state, and orange is
  // reserved for run events and the one CTA per screen.
  [RunStatus.ABORTED]: {
    label: 'Aborted',
    textClass: 'text-status-aborted',
    bgClass: 'bg-status-aborted-bg',
    border: 'solid',
  },
  [RunStatus.ARCHIVED]: {
    label: 'Archived',
    textClass: 'text-status-neutral',
    bgClass: 'bg-status-neutral-bg',
    border: 'solid',
  },
} satisfies Record<RunStatus, StatusMeta>;

/** The fallback for a status string no schema vouches for. Reads as "state unknown". */
const UNKNOWN_STATUS_META: StatusMeta = {
  label: 'Unknown',
  textClass: 'text-status-neutral',
  bgClass: 'bg-status-neutral-bg',
  border: 'solid',
};

function isRunStatus(value: string): value is RunStatus {
  return value in RUN_STATUS_META;
}

/**
 * Meta for a run status that arrived as a bare string.
 *
 * Callers holding a parsed `RunStatus` should index `RUN_STATUS_META` directly; this exists
 * for the render paths that receive `run.status` before it has been narrowed.
 */
export function runStatusMeta(status: RunStatus | string): StatusMeta {
  return isRunStatus(status) ? RUN_STATUS_META[status] : UNKNOWN_STATUS_META;
}

/** A quality flag always renders as glyph **and** label — colour is never the only signal. */
export interface QualityMeta {
  label: string;
  glyph: string;
  textClass: string;
  bgClass: string;
}

export const QUALITY_META = {
  good: {
    label: 'Good',
    glyph: '✓',
    textClass: 'text-quality-good',
    bgClass: 'bg-quality-good-bg',
  },
  suspect: {
    label: 'Suspect',
    glyph: '!',
    textClass: 'text-quality-suspect',
    bgClass: 'bg-quality-suspect-bg',
  },
  bad: {
    label: 'Bad',
    glyph: '✕',
    textClass: 'text-quality-bad',
    bgClass: 'bg-quality-bad-bg',
  },
} satisfies Record<Quality, QualityMeta>;

/**
 * Process states that are not run statuses: ingestion jobs and curation actions.
 *
 * Their vocabularies overlap the run lifecycle without matching it (`applied`, `reversed`,
 * `queued`), and both are typed as bare strings on the wire, so they get a word-level
 * mapping onto the same tokens rather than a second colour scheme of their own.
 */
const PROCESS_STATUS_META: Record<string, StatusMeta> = {
  applied: RUN_STATUS_META[RunStatus.COMPLETED],
  completed: RUN_STATUS_META[RunStatus.COMPLETED],
  succeeded: RUN_STATUS_META[RunStatus.COMPLETED],
  failed: RUN_STATUS_META[RunStatus.FAILED],
  reversed: { ...UNKNOWN_STATUS_META, label: 'Reversed' },
  cancelled: { ...UNKNOWN_STATUS_META, label: 'Cancelled' },
  pending: RUN_STATUS_META[RunStatus.PENDING],
  queued: { ...RUN_STATUS_META[RunStatus.PENDING], label: 'Queued' },
  running: RUN_STATUS_META[RunStatus.RUNNING],
  processing: { ...RUN_STATUS_META[RunStatus.RUNNING], label: 'Processing' },
};

/**
 * A snake_case wire code as a sentence-case word: `feed_start` reads `Feed start`.
 *
 * Shared rather than per-surface, because the same code shows up as a status badge, an
 * event label on a chart and a row in the events table, and three copies of "underscores
 * to spaces" is three chances for one of them to keep printing the raw enum. Sentence
 * case, not Title Case: the design's labels are `Feed start`, and only the first word of
 * a UI string is capitalised anywhere on this product.
 *
 * Returns the empty string for input that is only separators, so callers choose their own
 * fallback — a badge says "Unknown", a chart marker has nothing useful to say.
 */
export function humanizeCode(code: string): string {
  const words = code.replaceAll('_', ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : '';
}

export function processStatusMeta(status: string): StatusMeta {
  const known = PROCESS_STATUS_META[status.toLowerCase()];
  if (known) return known;
  return { ...UNKNOWN_STATUS_META, label: humanizeCode(status) || UNKNOWN_STATUS_META.label };
}
