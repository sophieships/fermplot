import { humanizeCode } from './status';
/**
 * A lazy chunk that failed to download (a deploy replaced it). React.lazy memoizes the
 * rejection, so an error boundary's reset re-throws it and only a full reload recovers.
 */
export function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  // Chromium, Firefox and Safari word the failed dynamic import differently.
  return /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed/i.test(
    error.message
  );
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  return 'An unexpected error occurred';
}

export function asError(error: unknown): Error {
  return error instanceof Error ? error : new Error(getErrorMessage(error));
}

export function serializeError(error: unknown): Record<string, unknown> {
  if (!(error instanceof Error)) {
    return { message: getErrorMessage(error), value: error };
  }

  const errorWithMetadata = error as Error & {
    body?: unknown;
    code?: unknown;
    details?: unknown;
    status?: unknown;
    statusCode?: unknown;
    statusText?: unknown;
  };
  return {
    name: error.name,
    message: error.message,
    ...(error.stack ? { stack: error.stack } : {}),
    ...(errorWithMetadata.code !== undefined ? { code: errorWithMetadata.code } : {}),
    ...(errorWithMetadata.status !== undefined ? { status: errorWithMetadata.status } : {}),
    ...(errorWithMetadata.statusCode !== undefined
      ? { statusCode: errorWithMetadata.statusCode }
      : {}),
    ...(errorWithMetadata.statusText !== undefined
      ? { statusText: errorWithMetadata.statusText }
      : {}),
    ...(errorWithMetadata.body !== undefined ? { body: errorWithMetadata.body } : {}),
    ...(errorWithMetadata.details !== undefined ? { details: errorWithMetadata.details } : {}),
  };
}

const MAX_DETAIL_LENGTH = 500;

export function detailEntryText(entry: unknown): string | null {
  if (typeof entry === 'string') return entry || null;
  if (!entry || typeof entry !== 'object') return null;
  const record = entry as Record<string, unknown>;
  const code = typeof record.code === 'string' ? record.code : null;
  // FastAPI validation errors expose `msg`; strict-mode warnings expose `message`.
  const message =
    typeof record.message === 'string'
      ? record.message
      : typeof record.msg === 'string'
        ? record.msg
        : null;
  return message ?? (code ? humanizeCode(code) : null);
}

function truncate(text: string): string {
  return text.length > MAX_DETAIL_LENGTH ? `${text.slice(0, MAX_DETAIL_LENGTH)}…` : text;
}

function describeApiBody(body: unknown): string | null {
  if (typeof body === 'string') {
    const text = body.trim();
    // A proxy's own error page (nginx answers 502, 504 and 413 itself) is markup, not a message.
    return text && !text.startsWith('<') ? truncate(body) : null;
  }
  if (!body || typeof body !== 'object') return null;

  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail) return truncate(detail);
  if (Array.isArray(detail)) {
    const entries = detail.map(detailEntryText).filter((entry): entry is string => Boolean(entry));
    return entries.length > 0 ? truncate(entries.join('; ')) : null;
  }
  if (detail && typeof detail === 'object') {
    // The strict-comparison payload: {message, warnings: [{code, message}, ...]}.
    const record = detail as Record<string, unknown>;
    const message = typeof record.message === 'string' ? record.message : null;
    const warnings = Array.isArray(record.warnings)
      ? record.warnings.map(detailEntryText).filter((entry): entry is string => Boolean(entry))
      : [];
    if (message && warnings.length > 0) return truncate(`${message}: ${warnings.join('; ')}`);
    if (message) return truncate(message);
    if (warnings.length > 0) return truncate(warnings.join('; '));
  }

  const message = (body as { message?: unknown }).message;
  if (typeof message === 'string' && message) return truncate(message);
  return null;
}

/**
 * One line for the console's first argument: `console.error('x', {…})` renders as "x: Object"
 * in a built bundle and hid the 422 detail behind a disclosure triangle (#536).
 */
export function describeError(error: unknown): string {
  if (!(error instanceof Error)) return getErrorMessage(error);

  const head =
    error.name && error.name !== 'Error' ? `${error.name}: ${error.message}` : error.message;
  const detail =
    describeApiBody((error as { body?: unknown }).body) ??
    firstZodIssueMessage((error as { errors?: unknown }).errors);
  return detail ? `${head} — ${detail}` : head;
}

export function logError(error: unknown, context?: Record<string, unknown>): void {
  console.error(`Error occurred: ${describeError(error)}`, {
    error: serializeError(error),
    context,
    timestamp: new Date().toISOString(),
  });
}

function firstZodIssueMessage(errors: unknown): string | null {
  if (!errors || typeof errors !== 'object') return null;
  const issues = (errors as { issues?: unknown }).issues ?? (errors as { errors?: unknown }).errors;
  if (!Array.isArray(issues) || issues.length === 0) return null;
  const first = issues[0] as { message?: unknown; path?: unknown };
  if (typeof first.message !== 'string') return null;
  const path =
    Array.isArray(first.path) && first.path.length > 0 ? `${first.path.join('.')}: ` : '';
  return `${path}${first.message}`;
}

function statusMessage(status: unknown): string | null {
  if (typeof status !== 'number') return null;
  if (status === 429) return 'Too many requests. Try again shortly.';
  if (status === 413) return 'This file exceeds the upload size limit. Export a smaller file.';
  if (status === 502 || status === 503 || status === 504) {
    return 'The server is unavailable. Try again shortly.';
  }
  if (status >= 500) return 'The server could not complete that. Try again shortly.';
  return null;
}

export function displayableError(text: string) {
  return !/^(?:[a-z]+_\w+|Something went wrong[.!]?)$|Traceback \(most recent call last\)|\n\s*at .+\(.+:\d+:\d+\)/i.test(
    text.trim()
  );
}

export function getApiErrorMessage(error: unknown): string {
  if (error instanceof Error) {
    if (error.name === 'APIError') {
      const { body, status } = error as { body?: unknown; status?: unknown };
      // A plain-text 5xx body is the framework's or a proxy's status line, not the app's detail.
      const serverText = typeof body === 'string' && typeof status === 'number' && status >= 500;
      const detail = serverText ? null : describeApiBody(body);
      if (
        detail &&
        displayableError(detail) &&
        !(status === 429 && detail === 'Rate limit exceeded')
      )
        return detail;
      const fallback = statusMessage(status);
      if (fallback) return fallback;
      if (status === 401) return 'Your session ended. Sign in again.';
      if (status === 403) return 'Access denied. Check your workspace or ask an administrator.';
      if (status === 404) return 'This item is unavailable. Check your workspace and reload.';
      return 'The request could not be completed. Check your entries and try again.';
    }
    if (error.name === 'ValidationError') {
      const detail = firstZodIssueMessage((error as { errors?: unknown }).errors);
      if (detail) return detail;
    }
  }
  const text = getErrorMessage(error);
  return displayableError(text) ? text : 'The request failed. Reload and try again.';
}
