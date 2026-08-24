import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { accessRequestsAPI } from '@/lib/api/endpoints/access-requests';
import { usePendingAccessRequestCount } from '../hooks/use-access-requests';

vi.mock('@/lib/api/endpoints/access-requests', () => ({
  accessRequestsAPI: { list: vi.fn() },
}));

function Badge({ enabled = true }: { enabled?: boolean }): React.ReactElement {
  const count = usePendingAccessRequestCount({ enabled });
  return <span data-testid="badge">{count === null ? 'unknown' : String(count)}</span>;
}

describe('usePendingAccessRequestCount', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.clearAllMocks();
    // staleTime 0, deliberately unlike lib/query-client.ts: the badge has to
    // carry its own freshness window rather than borrow the app-wide default,
    // which a future change to that default would take away without notice.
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

    // The badge is remounted by navigation between route groups; the poll is
    // what keeps the number current, so arriving again must not re-ask.
    await waitFor(() => expect(screen.getByTestId('badge')).toHaveTextContent('3'));
    expect(accessRequestsAPI.list).toHaveBeenCalledTimes(1);
  });

  it('asks nothing at all for a non-admin', async () => {
    renderBadge({ enabled: false });

    expect(screen.getByTestId('badge')).toHaveTextContent('unknown');
    expect(accessRequestsAPI.list).not.toHaveBeenCalled();
  });
});
