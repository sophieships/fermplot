import { useQuery } from '@tanstack/react-query';
import { act, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryProvider } from '@/components/query-provider';
import { SessionBoundary } from '@/components/session-boundary';
import { APIError } from '@/lib/api/errors';
import { getQueryClient } from '@/lib/query-client';

vi.mock('@/lib/query-client', () => ({ getQueryClient: vi.fn() }));
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

function PrivateView() {
  const query = useQuery({
    queryKey: ['private'],
    queryFn: async () => 'Private run name',
    staleTime: Infinity,
  });
  return <p>{query.data}</p>;
}

function renderPrivateView() {
  return renderAt(
    '/runs',
    <QueryProvider>
      <SessionBoundary>
        <PrivateView />
      </SessionBoundary>
    </QueryProvider>,
    { route: '__root__' }
  );
}

it.each([
  [401, { code: 'credential_revoked' }, 'mutation'],
  [401, 'Invalid session token', 'query'],
  [401, 'Missing session token', 'query'],
  [401, 'Principal deactivated', 'query'],
])(
  'clears cached results and removes painted private rows on %s %j',
  async (status, detail, source) => {
    const client = createTestQueryClient();
    vi.mocked(getQueryClient).mockReturnValue(client);
    const { router } = await renderPrivateView();
    await screen.findByText('Private run name');
    const secret = client
      .getMutationCache()
      .build(client, { mutationFn: async () => 'show-once-secret' });
    await act(async () => {
      await secret.execute(undefined);
    });
    const cachedWhenLeaving: number[] = [];
    router.history.subscribe(() => {
      cachedWhenLeaving.push(
        client.getQueryCache().getAll().length + client.getMutationCache().getAll().length
      );
    });
    const error = new APIError(status as number, 'Refused', { detail });
    await act(async () => {
      if (source === 'mutation') {
        await client
          .getMutationCache()
          .build(client, {
            mutationFn: async () => {
              throw error;
            },
          })
          .execute(undefined)
          .catch(() => undefined);
      } else {
        await client
          .fetchQuery({
            queryKey: ['refused'],
            queryFn: async () => {
              throw error;
            },
          })
          .catch(() => undefined);
      }
    });
    await waitFor(() => expect(screen.queryByText('Private run name')).toBeNull());
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent('Your session or workspace access has ended.');
    expect(notice).toHaveTextContent('Returning to sign in…');
    expect(notice).toHaveAttribute('data-slot', 'alert');
    expect(notice.closest('[data-slot="page-container"]')).not.toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
    await waitFor(() => expect(router.state.location.href).toBe('/login'));
    expect(router.history.length).toBe(1);
    expect(cachedWhenLeaving).toEqual([0]);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
    expect(client.getMutationCache().getAll()).toHaveLength(0);
  }
);

it('keeps the session for an ordinary hidden-object refusal', async () => {
  const client = createTestQueryClient();
  vi.mocked(getQueryClient).mockReturnValue(client);
  const { router } = await renderPrivateView();
  await screen.findByText('Private run name');
  await act(async () => {
    await client
      .fetchQuery({
        queryKey: ['hidden'],
        queryFn: async () => {
          throw new APIError(404, 'Not Found', { detail: { code: 'not_found' } });
        },
      })
      .catch(() => undefined);
  });
  expect(screen.getByText('Private run name')).toBeInTheDocument();
  expect(client.getQueryData(['private'])).toBe('Private run name');
  expect(router.state.location.href).toBe('/runs');
});
