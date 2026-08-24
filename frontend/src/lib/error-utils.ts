/**
 * A lazy chunk that failed to download, usually a deploy replacing the hashed
 * chunk a long-lived tab still wants. Worth singling out because next/dynamic
 * memoizes the rejection, so an error boundary's reset re-throws the same error
 * and only a full reload recovers.
 */
export function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  if (error.name === 'ChunkLoadError') return true;
  // The three message shapes, in order: webpack, native ESM, Firefox's wording.
  return /Loading (CSS )?chunk .* failed|Failed to fetch dynamically imported module|error loading dynamically imported module/i.test(
    error.message
  );
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  return 'An unexpected error occurred';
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

const MAX_LOGGED_DETAIL_LENGTH = 500;

/** Render one entry of a FastAPI/strict-mode detail payload to text. */
function detailEntryText(entry: unknown): string | null {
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
  if (code && message) return `${code}: ${message}`;
  return message ?? code;
}

function truncate(text: string): string {
  return text.length > MAX_LOGGED_DETAIL_LENGTH
    ? `${text.slice(0, MAX_LOGGED_DETAIL_LENGTH)}…`
    : text;
}

/**
 * Flatten an APIError response body to every detail line it carries.
 *
 * Deliberately not `apiBodyMessage`: that one picks the single most actionable
 * line to show a user, while a log wants the whole payload.
 */
function describeApiBody(body: unknown): string | null {
  if (typeof body === 'string') return body.trim() ? truncate(body) : null;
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
 * A one-line description of an error, for the console's first argument.
 *
 * `console.error('Error occurred:', {…})` renders as "Error occurred: Object"
 * in a built bundle, so the 422 detail that explains the failure sat behind a
 * disclosure triangle in a minified chunk (#536). The structured object still
 * follows for anyone who expands it; this line carries the payload.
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
  // The description leads so a collapsed console still shows what failed.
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

function apiBodyMessage(body: unknown): string | null {
  if (typeof body === 'string' && body.trim()) return body;
  if (!body || typeof body !== 'object') return null;
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first.msg === 'string') return first.msg;
  }
  const message = (body as { message?: unknown }).message;
  return typeof message === 'string' ? message : null;
}

/**
 * Resolve the most actionable user-facing message from an API-layer error,
 * preferring the backend's response detail (APIError) or the first Zod issue
 * (ValidationError) over the generic wrapper message.
 */
export function getApiErrorMessage(error: unknown): string {
  if (error instanceof Error) {
    if (error.name === 'APIError') {
      const detail = apiBodyMessage((error as { body?: unknown }).body);
      if (detail) return detail;
    }
    if (error.name === 'ValidationError') {
      const detail = firstZodIssueMessage((error as { errors?: unknown }).errors);
      if (detail) return detail;
    }
  }
  return getErrorMessage(error);
}
