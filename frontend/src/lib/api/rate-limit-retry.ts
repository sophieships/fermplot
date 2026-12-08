import { isAPIError } from './errors';

export const RATE_LIMIT_RETRY = {
  times: 3,
  delay: 5000,
  shouldRetry: (error: unknown, attempt: number) =>
    attempt < 3 && isAPIError(error) && error.status === 429,
};
