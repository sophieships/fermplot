import type { z } from 'zod';
import type { ResponsePreview, ScalarSourceEvidence } from '@/lib/api/endpoints/response-preview';
import { SHARED_REFUSALS } from '@/lib/api/problem';
import { formatCount } from '@/lib/format-number';
import {
  PREVIEW_REQUEST_BYTES,
  PREVIEW_TOTAL_SECONDS,
  type PreviewRefusalSchema,
} from '@/lib/validation/response-preview.schema';
import { DIMENSIONLESS_UNSUPPORTED } from './response-drafts';

export type PreviewRefusal = { text: string; reload: boolean; metricCode?: string };
export type PreviewRefusalDetail = z.infer<typeof PreviewRefusalSchema>['detail'];

export const PREVIEW_CANCELLED = 'The preview was canceled. Nothing was computed.';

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
  pilot_plan_inactive:
    'Ask an administrator to activate a reviewed catalog plan before previewing.',
  preview_plan_changed:
    'The approved plan changed while the preview ran. Reload the experiment and preview again.',
  pilot_plan_stale:
    'The approved plan is stale. Ask an operator to register and activate a plan for the current catalog.',
  preview_context_changed:
    'The run or experiment changed while the preview ran. Reload the experiment and preview again.',
  preview_catalogue_changed:
    'The metric catalog changed after the plan was approved. Review the catalog, then preview again.',
  metric_not_approved:
    'This metric is not covered by the approved plan, so it cannot be previewed. Reload the experiment.',
  output_conversion_not_approved:
    'This output unit or rate input basis is not covered by the approved plan, so it cannot be previewed. Reload the experiment.',
  dimensionless_unsupported: DIMENSIONLESS_UNSUPPORTED,
};

const UNNAMED_REFUSAL = 'The preview returned no result. Nothing was computed or saved.';

/**
 * Names the refusal in the caller's words. A 409 is the only class that a reload can resolve:
 * the plan or study context changed while the draft was open.
 */
export function previewRefusal(
  status: number,
  detail: PreviewRefusalDetail | null
): PreviewRefusal {
  if (detail?.metric_code)
    return {
      text: `${detail.metric_code} needs calculation approval from an installation administrator.`,
      metricCode: detail.metric_code,
      reload: false,
    };
  if (status === 429)
    return {
      text:
        detail?.limit === undefined
          ? 'Too many requests are in flight. Wait a moment and preview again.'
          : `${detail.scope === 'principal' ? 'You have reached your' : 'This workspace has reached its'} limit of ${detail.limit} interactive preparations. Wait for one to finish and preview again.`,
      reload: false,
    };
  return {
    text:
      detail && Object.hasOwn(REFUSAL_TEXT, detail.code)
        ? REFUSAL_TEXT[detail.code]
        : UNNAMED_REFUSAL,
    reload: status === 409 && detail?.code !== 'pilot_plan_inactive',
  };
}

type RetainedWindow = ResponsePreview['snapshot']['window'];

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

export function previewWindowSummary(window: RetainedWindow): string {
  switch (window.kind) {
    case 'all':
      return 'Every observation in the run';
    case 'interval':
      return `Time interval, ${window.start_hours} h to ${window.end_hours} h`;
    case 'phase':
      return `Phase, ${window.start_hours} h to ${window.end_hours} h`;
    case 'event_span':
      return `Between events, ${window.start_hours} h to ${window.end_hours} h`;
    case 'event':
      return `Event instant at ${window.event_hours} h`;
    case 'unresolved':
      return 'No window resolved';
    default:
      return 'Unknown window';
  }
}

export function sourceSummary(source: ScalarSourceEvidence): string {
  const role = Object.hasOwn(SOURCE_ROLE_LABELS, source.role)
    ? SOURCE_ROLE_LABELS[source.role]
    : 'Unknown source role';
  return `${role} · ${formatCount(source.byte_length)} bytes`;
}

export function elapsedLabel(elapsedMs: number): string {
  return `${(elapsedMs / 1000).toFixed(1)} s`;
}
