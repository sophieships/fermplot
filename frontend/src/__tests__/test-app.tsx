import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactElement, ReactNode } from 'react';
import { type RenderAtOptions, renderAt } from './memory-router';
import { createTestQueryClient } from './query-client';

export { TestAuthProvider } from './test-auth';

export interface RenderAppOptions extends RenderAtOptions {
  url?: string;
  queryClient?: QueryClient;
}

/** Renders `ui` as the app would at `url`: real router, query client and signed-in user. */
export async function renderApp(
  ui: ReactElement,
  {
    url = '/',
    // A client per render: a shared client would carry one case's cached reads into the next.
    queryClient = createTestQueryClient(),
    wrapper: Wrapper,
    ...options
  }: RenderAppOptions = {}
) {
  function AppProviders({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        {Wrapper ? <Wrapper>{children}</Wrapper> : children}
      </QueryClientProvider>
    );
  }
  return { ...(await renderAt(url, ui, { ...options, wrapper: AppProviders })), queryClient };
}
