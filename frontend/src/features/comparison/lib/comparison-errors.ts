import { isAPIError } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';

/**
 * The message for a failed `POST /runs/compare`: the strict payload `{message, warnings}`,
 * FastAPI's array of validation errors, or a plain string.
 */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const DEFAULT_STRICT_COMPATIBILITY_MESSAGE = 'Comparison compatibility check failed';
const INVALID_COMPARISON_REQUEST_MESSAGE = 'Invalid comparison request';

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

  // A bare `{code}` is what a 404 for an unreadable run carries; the compat message would claim a unit mismatch.
  if (isRecord(detail)) {
    const stated = typeof detail.message === 'string' && detail.message ? detail.message : null;
    const code = typeof detail.code === 'string' && detail.code ? humanizeCode(detail.code) : null;
    const message = stated ?? code ?? DEFAULT_STRICT_COMPATIBILITY_MESSAGE;
    const warnings = Array.isArray(detail.warnings) ? collectDetailEntries(detail.warnings) : [];
    return warnings.length > 0 ? `${message}: ${warnings.join('; ')}` : message;
  }

  // Array detail is FastAPI request validation, not the strict check, so the prefix is neutral.
  if (Array.isArray(detail)) {
    const entries = collectDetailEntries(detail);
    return entries.length > 0
      ? `${INVALID_COMPARISON_REQUEST_MESSAGE}: ${entries.join('; ')}`
      : null;
  }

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
