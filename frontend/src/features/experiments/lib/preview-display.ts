import type { z } from 'zod';
import { SHARED_REFUSALS } from '@/lib/api/problem';
import { formatCount } from '@/lib/format-number';
import type { RetainedWindow } from '@/lib/validation/prepared-study.schema';
import {
  PREVIEW_REQUEST_BYTES,
  PREVIEW_TOTAL_SECONDS,
  type PreviewRefusalSchema,
  type ScalarSourceEvidence,
} from '@/lib/validation/response-preview.schema';

export type PreviewRefusal = { text: string; reload: boolean };
export type PreviewRefusalDetail = z.infer<typeof PreviewRefusalSchema>['detail'];

export const PREVIEW_CANCELLED = 'The preview was cancelled. Nothing was computed.';

const REFUSAL_TEXT: Record<string, string> = {
  ...SHARED_REFUSALS,
  preview_deadline_exceeded: `The preview did not finish inside its ${PREVIEW_TOTAL_SECONDS} seconds. Narrow the window or bind one acquisition, then preview again.`,
  preview_runtime_unavailable:
    'The preview runtime did not answer. Nothing was computed; preview again.',
  preview_busy: 'The preview runtime is busy. Wait a moment and preview again.',
  preview_input_limit:
    'This run has more eligible observations than a preview reads. Narrow the window or bind one acquisition.',
  preview_payload_too_large:
    'The evidence for this draft is larger than a preview returns. Narrow the window or bind one acquisition.',
  preview_request_too_large: `This draft is larger than the ${PREVIEW_REQUEST_BYTES / 1024} KiB a preview accepts. Remove some explicit run bindings.`,
  preview_validation_failed:
    'The server refused this draft definition. Review the fields and preview again.',
  preview_cancelled: PREVIEW_CANCELLED,
  preview_capability_disabled: 'Response previews are unavailable. Reload the experiment.',
  preview_containment_unproven:
    'The preview finished, but the sandbox exit could not be confirmed, so its result was withheld. Preview again.',
  preview_plan_changed:
    'The approved plan changed while the preview ran. Reload the experiment and preview again.',
  preview_context_changed:
    'The run or experiment changed while the preview ran. Reload the experiment and preview again.',
  preview_catalogue_changed:
    'The metric catalogue changed after the plan was approved. Review the catalogue, then preview again.',
  metric_not_approved:
    'This metric is not covered by the approved plan, so it cannot be previewed. Reload the experiment.',
  output_conversion_not_approved:
    'This output unit or rate input basis is not covered by the approved plan, so it cannot be previewed. Reload the experiment.',
};

const UNNAMED_REFUSAL = 'The preview returned no result. Nothing was computed or saved.';

/**
 * Names the refusal in the caller's words. A 409 is the only class that a reload can resolve:
 * the plan, the study context or the capability moved under a draft that is still valid.
 */
export function previewRefusal(
  status: number,
  detail: PreviewRefusalDetail | null
): PreviewRefusal {
  if (status === 429)
    return {
      text:
        detail?.limit === undefined
          ? 'Too many requests are in flight. Wait a moment and preview again.'
          : `${detail.scope === 'principal' ? 'You have reached your' : 'This workspace has reached its'} limit of ${detail.limit} interactive preparations. Wait for one to finish and preview again.`,
      reload: false,
    };
  return {
    text: (detail && REFUSAL_TEXT[detail.code]) ?? UNNAMED_REFUSAL,
    reload: status === 409,
  };
}

export const ACCOUNTING_LABELS = {
  included: 'Included',
  quality_excluded: 'Excluded — quality',
  missing_value: 'Excluded — no value',
  untimed: 'Excluded — no time',
  outside_window: 'Excluded — outside the window',
  non_finite: 'Excluded — not a finite number',
} as const;

export const SOURCE_ROLE_LABELS = {
  original_upload: 'Original upload',
  synthetic_truth: 'Synthetic truth',
} as const;

const WINDOW_SUMMARIES: Record<RetainedWindow['kind'], (window: RetainedWindow) => string> = {
  all: () => 'Every observation in the run',
  interval: (window) => `Time interval, ${window.start_hours} h to ${window.end_hours} h`,
  phase: (window) => `Phase, ${window.start_hours} h to ${window.end_hours} h`,
  event: (window) => `Event instant at ${window.event_hours} h`,
  unresolved: () => 'No window resolved',
};

/** The window the evaluation actually used, never the one the draft asked for. */
export function previewWindowSummary(window: RetainedWindow): string {
  return WINDOW_SUMMARIES[window.kind](window);
}

export function sourceSummary(source: ScalarSourceEvidence): string {
  return `${SOURCE_ROLE_LABELS[source.role]} · ${formatCount(source.byte_length)} bytes`;
}

export function elapsedLabel(elapsedMs: number): string {
  return `${(elapsedMs / 1000).toFixed(1)} s`;
}
