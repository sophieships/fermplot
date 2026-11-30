import { QueryCache, QueryClient } from '@tanstack/react-query';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';

function isCancellation(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

export function makeQueryClient() {
  return new QueryClient({
    // The one place a failed query is recorded: a queryFn that logged as well would write a
    // record per attempt, and `retry: 1` makes two of them for every visible failure.
    queryCache: new QueryCache({
      onError: (error, query) => {
        if (isCancellation(error)) return;
        if (isAPIError(error) && error.status === query.meta?.handledErrorStatus) return;
        logError(error, { queryKey: query.queryKey });
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 5 * 60 * 1000, // 5 minutes
        gcTime: 10 * 60 * 1000, // 10 minutes
        retry: 1,
        refetchOnWindowFocus: false,
      },
    },
  });
}

let browserQueryClient: QueryClient | undefined;

export function getQueryClient() {
  if (typeof window === 'undefined') {
    return makeQueryClient();
  }
  if (!browserQueryClient) {
    browserQueryClient = makeQueryClient();
  }
  return browserQueryClient;
}

export function retryUnlessRefused(attempt: number, error: unknown): boolean {
  return !isAccessRefusal(error) && attempt < 1;
}
