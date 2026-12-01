import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import RunDetailView from '@/features/runs/run-detail-view';

export function renderPage(url: string, client: QueryClient = createTestQueryClient()) {
  return renderAt(url, <RunDetailView />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}
