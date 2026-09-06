import { screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import ExperimentDetailView from '../experiment-detail-view';

const access = vi.hoisted(() => ({ responses: false, temporaryError: false }));
vi.mock('@/lib/api/endpoints/experiment-responses', () => ({
  experimentResponsesAPI: { list: vi.fn(), save: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/experiment-actions', () => ({ experimentActionsAPI: {} }));
vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { get: vi.fn(), activity: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/runs', () => ({ runsAPI: { list: vi.fn() } }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/experiments/x',
  useSearchParams: () => new URLSearchParams(),
}));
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
const experiment: ExperimentDetail = {
  id,
  name: 'Gated study',
  objective: null,
  description: null,
  program: null,
  experiment_type: 'unknown',
  owner_membership_id: null,
  predecessor_id: null,
  owner: null,
  predecessor: null,
  status: 'planned',
  legacy_status: null,
  record_revision: '1',
  context_revision: '1',
  run_count: 0,
  planned_unit_count: 0,
  bound_unit_count: 0,
  started_at: null,
  completed_at: null,
  archived_at: null,
  archived_from_status: null,
  capabilities: { responses: false },
  created_at: '2026-09-05T00:00:00Z',
  updated_at: '2026-09-05T00:00:00Z',
};

beforeEach(() => {
  vi.clearAllMocks();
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

it('shows the Results tab once the session advertises response reads', async () => {
  access.responses = true;
  renderWithProviders(<ExperimentDetailView experimentId={id} />);
  expect(await screen.findByRole('tab', { name: 'Results' })).toBeInTheDocument();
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
