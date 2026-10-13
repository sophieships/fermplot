import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render } from '@testing-library/react';
import RunDetailPage from '@/app/(dashboard)/runs/[id]/page';
import { navigation } from '@/__tests__/navigation-mock';
import { createTestQueryClient } from '@/__tests__/query-client';

export function openRun(id: string): void {
  navigation.pathname = `/runs/${id}`;
  navigation.params = { id };
}

export function renderPage(client: QueryClient = createTestQueryClient()): RenderResult {
  return render(<RunDetailPage />, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}
