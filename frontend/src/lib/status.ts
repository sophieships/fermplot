import { RunStatus } from '@/lib/run-status';
import type { Quality } from '@/lib/validation/common.schema';

/** `textClass`/`bgClass` name theme tokens, never a raw Tailwind palette colour. */
export interface StatusMeta {
  label: string;
  textClass: string;
  bgClass: string;
  border: 'dashed' | 'solid';
}

// `satisfies Record<RunStatus, StatusMeta>`: a `RunStatus` member without a row here is a
// type error.
export const RUN_STATUS_META = {
  [RunStatus.DRAFT]: {
    label: 'Draft',
    textClass: 'text-status-neutral',
    bgClass: 'bg-status-neutral-bg',
    border: 'dashed',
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
  [RunStatus.ARCHIVED]: {
    label: 'Archived',
    textClass: 'text-status-neutral',
    bgClass: 'bg-status-neutral-bg',
    border: 'solid',
  },
} satisfies Record<RunStatus, StatusMeta>;

const UNKNOWN_STATUS_META: StatusMeta = {
  label: 'Unknown',
  textClass: 'text-status-neutral',
  bgClass: 'bg-status-neutral-bg',
  border: 'solid',
};

export const NEUTRAL: StatusMeta = {
  label: '',
  textClass: 'text-status-neutral',
  bgClass: 'bg-status-neutral-bg',
  border: 'solid',
};

export const CAUTION: StatusMeta = {
  label: '',
  textClass: 'text-warning',
  bgClass: 'bg-warning-bg',
  border: 'solid',
};

function isRunStatus(value: string): value is RunStatus {
  return value in RUN_STATUS_META;
}

export function runStatusMeta(status: RunStatus | string): StatusMeta {
  return isRunStatus(status) ? RUN_STATUS_META[status] : UNKNOWN_STATUS_META;
}

/** A quality flag renders as glyph and label; colour is never the only signal. */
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

const FAILED: StatusMeta = {
  label: 'Failed',
  textClass: 'text-error',
  bgClass: 'bg-error-bg',
  border: 'solid',
};

const PROCESS_STATUS_META: Record<string, StatusMeta> = {
  applied: RUN_STATUS_META[RunStatus.COMPLETED],
  completed: RUN_STATUS_META[RunStatus.COMPLETED],
  succeeded: { ...RUN_STATUS_META[RunStatus.COMPLETED], label: 'Succeeded' },
  failed: FAILED,
  dead_letter: FAILED,
  reversed: { ...UNKNOWN_STATUS_META, label: 'Reversed' },
  superseded: { ...UNKNOWN_STATUS_META, label: 'Superseded' },
  orphaned: { ...CAUTION, label: 'Orphaned' },
  cancelled: { ...UNKNOWN_STATUS_META, label: 'Canceled' },
  pending: { ...CAUTION, label: 'Pending' },
  queued: { ...CAUTION, label: 'Queued' },
  running: RUN_STATUS_META[RunStatus.RUNNING],
  processing: { ...RUN_STATUS_META[RunStatus.RUNNING], label: 'Processing' },
};

const ACRONYMS: Record<string, string> = { id: 'ID', ids: 'IDs', ph: 'pH', utc: 'UTC' };

/**
 * `feed_start` reads `Feed start` (sentence case, not Title Case), `vessel_id` reads
 * `Vessel ID` and `ph_setpoint` reads `pH setpoint`. Returns `""` for separator-only input
 * so callers choose their own fallback.
 */
export function humanizeCode(code: string): string {
  return code
    .split('_')
    .map((word) => word.trim())
    .filter(Boolean)
    .map((word, index) => {
      const key = word.toLowerCase();
      if (Object.hasOwn(ACRONYMS, key)) return ACRONYMS[key];
      return index === 0 ? word.charAt(0).toUpperCase() + word.slice(1) : word;
    })
    .join(' ');
}

export function processStatusMeta(status: string): StatusMeta {
  const key = status.toLowerCase();
  if (Object.hasOwn(PROCESS_STATUS_META, key)) return PROCESS_STATUS_META[key];
  return {
    ...UNKNOWN_STATUS_META,
    label: humanizeCode(status) || UNKNOWN_STATUS_META.label,
  };
}

// Info, not running orange or success green: an active experiment is a study in progress,
// not a reactor mid-batch and not a finished result.
const EXPERIMENT_STATUS_META: Record<string, StatusMeta> = {
  planned: { ...RUN_STATUS_META[RunStatus.DRAFT], label: 'Planned' },
  completed: RUN_STATUS_META[RunStatus.COMPLETED],
  legacy: { ...UNKNOWN_STATUS_META, label: 'Unclassified' },
  active: {
    label: 'Active',
    textClass: 'text-info',
    bgClass: 'bg-info-bg',
    border: 'solid',
  },
  archived: RUN_STATUS_META[RunStatus.ARCHIVED],
};

export function experimentStatusMeta(status: string): StatusMeta {
  const known = EXPERIMENT_STATUS_META[status.toLowerCase()];
  if (known) return known;
  return {
    ...UNKNOWN_STATUS_META,
    label: humanizeCode(status) || UNKNOWN_STATUS_META.label,
  };
}
