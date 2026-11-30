import { screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { navigation } from '@/__tests__/navigation-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import ExperimentDetailView from '../experiment-detail-view';

const access = vi.hoisted(() => ({ responses: false, temporaryError: false }));
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { list: vi.fn(), save: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({ experimentActionsAPI: {} }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiment-actions')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { get: vi.fn(), activity: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (operation: string) =>
      operation.startsWith('responses.') ? access.responses && !access.temporaryError : true,
    retains: (operation: string) => (operation.startsWith('responses.') ? access.responses : true),
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const id = 'ffffffff-1111-4222-8333-444444444444';
const experiment: ExperimentDetail = experimentFixture({
  id,
  name: 'Gated study',
});

beforeEach(() => {
  vi.clearAllMocks();
  navigation.pathname = '/experiments/x';
  access.responses = false;
  access.temporaryError = false;
  vi.mocked(experimentsAPI.get).mockResolvedValue(experiment);
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0, limit: 25, offset: 0 });
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${id}:1"`,
  });
});

it('leaves no Results tab and reads nothing while the session lacks response reads', async () => {
  renderWithProviders(<ExperimentDetailView experimentId={id} />);
  await screen.findByRole('tab', { name: 'Design' });
  expect(screen.queryByRole('tab', { name: 'Results' })).toBeNull();
  expect(experimentResponsesAPI.list).not.toHaveBeenCalled();
});

it('keeps Results mounted through a temporary discovery failure and removes it on revocation', async () => {
  access.responses = true;
  const view = renderWithProviders(<ExperimentDetailView experimentId={id} />);
  await screen.findByRole('tab', { name: 'Results' });
  access.temporaryError = true;
  view.rerender(<ExperimentDetailView experimentId={id} />);
  expect(screen.getByRole('tab', { name: 'Results' })).toBeInTheDocument();
  access.responses = false;
  view.rerender(<ExperimentDetailView experimentId={id} />);
  expect(screen.queryByRole('tab', { name: 'Results' })).toBeNull();
});
