import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { accessRequestsAPI } from '@/lib/api/endpoints/access-requests';
import { usePendingAccessRequestCount } from '../use-pending-access-request-count';

vi.mock(
  '@/lib/api/endpoints/access-requests',
  () =>
    ({
      accessRequestsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/access-requests')>
);

function Badge({ enabled = true }: { enabled?: boolean }): React.ReactElement {
  const count = usePendingAccessRequestCount({ enabled });
  return <span data-testid="badge">{count === null ? 'unknown' : String(count)}</span>;
}

describe('usePendingAccessRequestCount', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.clearAllMocks();
    // staleTime 0, unlike lib/query-client.ts: the badge carries its own freshness window.
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 } },
    });
    vi.mocked(accessRequestsAPI.list).mockResolvedValue({ requests: [], total: 3 });
  });

  afterEach(() => {
    cleanup();
    queryClient.clear();
  });

  function renderBadge(props: { enabled?: boolean } = {}) {
    return render(
      <QueryClientProvider client={queryClient}>
        <Badge {...props} />
      </QueryClientProvider>
    );
  }

  it('does not re-ask when the sidebar remounts inside its refresh window', async () => {
    const first = renderBadge();
    await waitFor(() => expect(screen.getByTestId('badge')).toHaveTextContent('3'));
    first.unmount();

    renderBadge();

    await waitFor(() => expect(screen.getByTestId('badge')).toHaveTextContent('3'));
    expect(accessRequestsAPI.list).toHaveBeenCalledTimes(1);
  });

  it('asks nothing at all for a non-admin', async () => {
    renderBadge({ enabled: false });

    expect(screen.getByTestId('badge')).toHaveTextContent('unknown');
    expect(accessRequestsAPI.list).not.toHaveBeenCalled();
  });
});
