import type { components } from '@/lib/api/generated/openapi';
import { humanizeCode } from '@/lib/status';

export type ChangeReason = components['schemas']['ChangeReason'];

export const CHANGE_REASON_NOTE_MAX_LENGTH = 500;

const CHANGE_REASON_LABELS = {
  correction: 'Correction',
  recalibration: 'Recalibration',
  data_curation: 'Data curation',
  protocol_update: 'Protocol update',
  cleanup: 'Cleanup',
  other: 'Other',
} satisfies Record<ChangeReason, string>;

export const CHANGE_REASONS: readonly ChangeReason[] = [
  'correction',
  'recalibration',
  'data_curation',
  'protocol_update',
  'cleanup',
  'other',
];

export interface ChangeReasonValue {
  change_reason: ChangeReason | null;
  change_reason_note: string;
}

export interface RequiredChangeReason {
  change_reason: ChangeReason;
  change_reason_note?: string;
}

export function formatChangeReason(reason: string): string {
  if (Object.hasOwn(CHANGE_REASON_LABELS, reason)) {
    return CHANGE_REASON_LABELS[reason as ChangeReason];
  }
  return humanizeCode(reason) || 'Unknown reason';
}

export function validateChangeReason(
  value: ChangeReasonValue,
  options: { required?: boolean } = {}
): string | null {
  const note = value.change_reason_note.trim();
  if (value.change_reason === null) {
    if (note.length > 0) return 'Select a change reason before adding a note.';
    if (options.required) return 'Select a change reason.';
    return null;
  }
  if (value.change_reason === 'other' && note.length === 0) {
    return 'Enter a note when selecting Other.';
  }
  if (note.length > CHANGE_REASON_NOTE_MAX_LENGTH) {
    return `Note must be ${CHANGE_REASON_NOTE_MAX_LENGTH} characters or fewer.`;
  }
  return null;
}

export function toChangeReasonPayload(value: ChangeReasonValue): {
  change_reason?: ChangeReason;
  change_reason_note?: string;
} {
  if (value.change_reason === null) return {};
  const note = value.change_reason_note.trim();
  return note.length > 0
    ? { change_reason: value.change_reason, change_reason_note: note }
    : { change_reason: value.change_reason };
}

export function toRequiredChangeReasonPayload(
  value: ChangeReasonValue
): RequiredChangeReason | null {
  if (validateChangeReason(value, { required: true }) !== null || value.change_reason === null) {
    return null;
  }
  const note = value.change_reason_note.trim();
  return note.length > 0
    ? { change_reason: value.change_reason, change_reason_note: note }
    : { change_reason: value.change_reason };
}
