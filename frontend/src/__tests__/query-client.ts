import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement, type ReactNode } from 'react';
import { type TestAuth, TestAuthProvider } from './test-auth';

export function createTestQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 0 } } });
}

export function testQueryWrapper(client = createTestQueryClient(), auth?: TestAuth) {
  return function TestQueryWrapper({ children }: { children: ReactNode }) {
    return createElement(
      QueryClientProvider,
      { client },
      createElement(TestAuthProvider, { auth }, children)
    );
  };
}
