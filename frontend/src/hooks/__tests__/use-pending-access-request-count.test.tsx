import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { usePendingAccessRequestCount } from '../use-pending-access-request-count';

function Badge({ enabled = true }: { enabled?: boolean }): React.ReactElement {
  const count = usePendingAccessRequestCount({ enabled });
  return <span data-testid="badge">{count === null ? 'unknown' : String(count)}</span>;
}

describe('usePendingAccessRequestCount', () => {
  let api: ApiFetchStub;
  let queryClient: QueryClient;

  beforeEach(() => {
    // staleTime 0, unlike lib/query-client.ts: the badge carries its own freshness window.
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 } },
    });
    api = stubApiFetch();
    api.on('get', '/api/access-requests', { requests: [], total: 3 });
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
    const asked = api.requestsTo('get', '/api/access-requests');
    expect(asked.map(({ query }) => query.get('status'))).toEqual(['pending']);
  });

  it('asks nothing at all for a non-admin', async () => {
    renderBadge({ enabled: false });

    expect(screen.getByTestId('badge')).toHaveTextContent('unknown');
    expect(api.requests).toEqual([]);
  });
});
