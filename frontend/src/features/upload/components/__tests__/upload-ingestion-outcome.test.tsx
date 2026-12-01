import { QueryClientProvider } from '@tanstack/react-query';
import { act, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { makeQueryClient } from '@/lib/query-client';
import { profileMatch } from '@/lib/validation/__tests__/source-profile-fixtures';
import { SourceProfileLine } from '../upload-ingestion-outcome';

const count = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api/endpoints/source-files', () => ({ sourceFilesAPI: { count } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', isSwitching: false }),
}));

it('counts the staged files again for the next outcome, after one was consumed', async () => {
  const profile = profileMatch('exact').profile;
  const client = makeQueryClient();
  const outcomes = (second: boolean) => (
    <QueryClientProvider client={client}>
      <SourceProfileLine profile={profile} />
      {second && <SourceProfileLine profile={profile} />}
    </QueryClientProvider>
  );
  count.mockResolvedValue({ count: 2 });
  const view = await renderAt('/', outcomes(false));
  await screen.findByText('· 2 staged files match');

  count.mockResolvedValue({ count: 1 });
  await act(async () => view.rerender(outcomes(true)));

  expect(await screen.findAllByText('· 1 staged file matches')).toHaveLength(2);
  expect(screen.queryByText('· 2 staged files match')).toBeNull();
});
