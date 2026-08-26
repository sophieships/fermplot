import { isAPIError } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';

/**
 * What a failed `POST /runs/compare` says to a reader.
 *
 * The endpoint rejects a comparison in three different shapes: the structured
 * strict-compatibility payload (`{message, warnings: [...]}`), FastAPI's own array of
 * validation errors, and a plain `HTTPException` string. Each carries something the
 * reader can act on, and `err.message` alone — "Request failed with status 422" — carries
 * none of it.
 */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const DEFAULT_STRICT_COMPATIBILITY_MESSAGE = 'Comparison compatibility check failed';
const INVALID_COMPARISON_REQUEST_MESSAGE = 'Invalid comparison request';

/** Render a single detail entry (a strict warning or FastAPI validation error) to text. */
function formatDetailEntry(entry: unknown): string | null {
  if (typeof entry === 'string') return entry || null;
  if (!isRecord(entry)) return null;
  const code = typeof entry.code === 'string' ? entry.code : null;
  // FastAPI validation errors expose `msg`; strict warnings expose `message`.
  const message =
    typeof entry.message === 'string'
      ? entry.message
      : typeof entry.msg === 'string'
        ? entry.msg
        : null;
  if (code && message) return `${code}: ${message}`;
  return message ?? code;
}

function collectDetailEntries(entries: unknown[]): string[] {
  return entries.map(formatDetailEntry).filter((entry): entry is string => Boolean(entry));
}

export function formatStrictComparisonError(err: unknown): string | null {
  if (!isAPIError(err) || !isRecord(err.body)) return null;
  const detail = err.body.detail;

  // Object detail: the structured strict-mode payload {message, warnings: [...]}, or a
  // bare {code} — which is what a 404 for an unreadable run carries. Falling through to
  // the compatibility message told the reader their units disagreed when the run was
  // simply not there; the code is humanised instead, because it is the only fact sent.
  if (isRecord(detail)) {
    const stated = typeof detail.message === 'string' && detail.message ? detail.message : null;
    const code = typeof detail.code === 'string' && detail.code ? humanizeCode(detail.code) : null;
    const message = stated ?? code ?? DEFAULT_STRICT_COMPATIBILITY_MESSAGE;
    const warnings = Array.isArray(detail.warnings) ? collectDetailEntries(detail.warnings) : [];
    return warnings.length > 0 ? `${message}: ${warnings.join('; ')}` : message;
  }

  // Array detail comes from FastAPI request validation, not the strict-compat
  // check (which is always object-shaped), so use a neutral request prefix.
  if (Array.isArray(detail)) {
    const entries = collectDetailEntries(detail);
    return entries.length > 0
      ? `${INVALID_COMPARISON_REQUEST_MESSAGE}: ${entries.join('; ')}`
      : null;
  }

  // String detail: a plain HTTPException message.
  if (typeof detail === 'string' && detail) {
    return detail;
  }

  return null;
}

export function formatComparisonError(err: unknown): string {
  return (
    formatStrictComparisonError(err) ??
    (err instanceof Error ? err.message : 'Failed to load comparison')
  );
}

/**
 * Choose the error to surface when both comparison requests fail.
 *
 * The selected-metrics request is what the user asked for, so its error wins by
 * default. But when only the available-metrics request carries a structured API
 * detail body, prefer it so those actionable diagnostics are not lost.
 */
export function mostActionableComparisonError(
  selectedReason: unknown,
  availableReason: unknown
): unknown {
  if (formatStrictComparisonError(selectedReason) !== null) return selectedReason;
  if (formatStrictComparisonError(availableReason) !== null) return availableReason;
  return selectedReason;
}
