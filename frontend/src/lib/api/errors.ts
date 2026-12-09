export class APIError extends Error {
  constructor(
    public status: number,
    public statusText: string,
    public body?: unknown
  ) {
    super(`API Error: ${status} ${statusText}`);
    this.name = 'APIError';
  }
}

export class ValidationError extends Error {
  constructor(
    message: string,
    public errors: unknown
  ) {
    super(message);
    this.name = 'ValidationError';
  }
}

/** A request the client refused to send, so the server holds no trace of it. */
export class UnsentRequestError extends Error {
  constructor(
    message: string,
    public errors: unknown
  ) {
    super(message);
    this.name = 'UnsentRequestError';
  }
}

export class NetworkError extends Error {
  constructor(
    message: string,
    public override cause?: unknown
  ) {
    super(message);
    this.name = 'NetworkError';
  }
}

export class TimeoutError extends Error {
  constructor(
    message: string,
    public timeout: number
  ) {
    super(message);
    this.name = 'TimeoutError';
  }
}

export function isAPIError(error: unknown): error is APIError {
  return error instanceof APIError;
}

export function isValidationError(error: unknown): error is ValidationError {
  return error instanceof ValidationError;
}

export function isUnsentRequest(error: unknown): error is UnsentRequestError {
  return error instanceof UnsentRequestError;
}

export function isNetworkError(error: unknown): error is NetworkError {
  return error instanceof NetworkError;
}

export function isTimeoutError(error: unknown): error is TimeoutError {
  return error instanceof TimeoutError;
}

export function isAccessRefusal(error: unknown): boolean {
  return isAPIError(error) && [401, 403, 404].includes(error.status);
}
