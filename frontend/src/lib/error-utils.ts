export class AppError extends Error {
  constructor(
    message: string,
    public code?: string,
    public statusCode?: number,
    public details?: unknown
  ) {
    super(message);
    this.name = 'AppError';
  }
}

export class AuthenticationError extends AppError {
  constructor(message: string, details?: unknown) {
    super(message, 'AUTHENTICATION_ERROR', 401, details);
    this.name = 'AuthenticationError';
  }
}

export class AuthorizationError extends AppError {
  constructor(message: string, details?: unknown) {
    super(message, 'AUTHORIZATION_ERROR', 403, details);
    this.name = 'AuthorizationError';
  }
}

export class NotFoundError extends AppError {
  constructor(message: string, details?: unknown) {
    super(message, 'NOT_FOUND', 404, details);
    this.name = 'NotFoundError';
  }
}

export function isAppError(error: unknown): error is AppError {
  return error instanceof AppError;
}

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

export function logError(error: unknown, context?: Record<string, unknown>): void {
  console.error('Error occurred:', {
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
