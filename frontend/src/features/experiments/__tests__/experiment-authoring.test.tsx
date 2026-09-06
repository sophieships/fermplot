import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { APIError, NetworkError } from '@/lib/api/errors';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { ExperimentAuthoring } from '../components/experiment-authoring';

const auth = vi.hoisted(() => ({
  role: 'scientist',
  capability: true,
  unavailable: false,
  scopeKey: 'person:workspace',
}));
const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => auth.capability && !auth.unavailable,
    retains: () => auth.capability,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { active_workspace: { role: auth.role } },
    scopeKey: auth.scopeKey,
    isSwitching: false,
  }),
}));
vi.mock('next/navigation', () => ({ useRouter: () => navigation }));
vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: {
    create: vi.fn(),
    update: vi.fn(),
    get: vi.fn(),
    owners: vi.fn(),
    facets: vi.fn(),
    list: vi.fn(),
  },
}));
const id = 'ffffffff-1111-4222-8333-444444444444';
const experiment: ExperimentDetail = {
  id,
  name: 'Feed study',
  status: 'planned',
  run_count: 0,
  created_at: '2026-09-05T00:00:00Z',
  updated_at: '2026-09-05T00:00:00Z',
  objective: null,
  description: null,
  experiment_type: 'optimization',
  program: null,
  legacy_status: null,
  owner_membership_id: null,
  predecessor_id: null,
  owner: null,
  predecessor: null,
  record_revision: '1',
  context_revision: '1',
  planned_unit_count: 0,
  bound_unit_count: 0,
  started_at: null,
  completed_at: null,
  archived_at: null,
  archived_from_status: null,
  capabilities: { responses: false },
};
const receipt = {
  receipt_id: id,
  operation: 'experiment.create' as const,
  idempotency_key: 'saved-key',
  status_code: 201,
  committed_at: experiment.created_at,
  result: {
    kind: 'experiment' as const,
    id,
    record_revision: '1',
    context_revision: '1',
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  for (const method of Object.values(experimentsAPI)) vi.mocked(method).mockReset();
  auth.role = 'scientist';
  auth.capability = true;
  auth.unavailable = false;
  auth.scopeKey = 'person:workspace';
  vi.mocked(experimentsAPI.get).mockResolvedValue(experiment);
  vi.mocked(experimentsAPI.create).mockResolvedValue(receipt);
});
async function fillCreate() {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'New experiment' }));
  await user.type(screen.getByLabelText(/Name/), 'Feed study');
  await user.selectOptions(screen.getByLabelText(/Experiment type/), 'optimization');
  return user;
}

describe('Experiment metadata authoring', () => {
  it('retries a lost response with the identical command before fetching detail', async () => {
    vi.mocked(experimentsAPI.create).mockRejectedValueOnce(new NetworkError('Response lost'));
    renderWithProviders(<ExperimentAuthoring />);
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith(`/experiments/${id}`));
    const [first, retry] = vi.mocked(experimentsAPI.create).mock.calls;
    expect(retry.slice(0, 2)).toEqual(first.slice(0, 2));
    expect(experimentsAPI.get).toHaveBeenCalledTimes(1);
  });

  it('retries only the detail fetch after a confirmed receipt', async () => {
    vi.mocked(experimentsAPI.get).mockRejectedValueOnce(new NetworkError('Read failed'));
    renderWithProviders(<ExperimentAuthoring />);
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalled());
    expect(experimentsAPI.create).toHaveBeenCalledTimes(1);
    expect(experimentsAPI.get).toHaveBeenCalledTimes(2);
  });

  it('preserves a stale draft and requires review of the latest revision', async () => {
    vi.mocked(experimentsAPI.update)
      .mockRejectedValueOnce(new APIError(412, 'Precondition failed'))
      .mockResolvedValue({
        ...receipt,
        operation: 'experiment.update',
        status_code: 200,
      });
    vi.mocked(experimentsAPI.get).mockResolvedValue({
      ...experiment,
      name: 'Remote title',
      record_revision: '2',
    });
    renderWithProviders(<ExperimentAuthoring experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.clear(screen.getByLabelText(/Name/));
    await user.type(screen.getByLabelText(/Name/), 'My draft');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    expect(await screen.findByText('Remote title')).toBeInTheDocument();
    expect(screen.getByLabelText(/Name/)).toHaveValue('My draft');
    await user.click(
      screen.getByRole('button', {
        name: 'Use latest revision and keep my draft',
      })
    );
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(experimentsAPI.update).toHaveBeenCalledTimes(2));
    const calls = vi.mocked(experimentsAPI.update).mock.calls;
    expect(calls[0][3]).toBe('1');
    expect(calls[1][3]).toBe('2');
    expect(calls[0][2]).not.toBe(calls[1][2]);
  });

  it('shows read-only lifecycle reasons and hides authoring below scientist', () => {
    const view = renderWithProviders(
      <ExperimentAuthoring experiment={{ ...experiment, status: 'completed' }} />
    );
    expect(screen.getByText(/Completed experiment metadata is read-only/)).toBeInTheDocument();
    auth.role = 'viewer';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
  });

  it('clears private drafts when the workspace scope changes', async () => {
    const view = renderWithProviders(<ExperimentAuthoring />);
    await fillCreate();
    auth.scopeKey = 'person:another-workspace';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'New experiment' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('');
  });
  it('closes an unconfirmed request and recovers the same command when reopened', async () => {
    vi.mocked(experimentsAPI.create).mockRejectedValueOnce(new NetworkError('Response lost'));
    renderWithProviders(<ExperimentAuthoring />);
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Recover saved request' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
    await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalled());
    const [first, retry] = vi.mocked(experimentsAPI.create).mock.calls;
    expect(retry.slice(0, 2)).toEqual(first.slice(0, 2));
  });

  it('discards the private draft when a conflict reload loses access', async () => {
    vi.mocked(experimentsAPI.update).mockRejectedValueOnce(
      new APIError(412, 'Precondition failed')
    );
    vi.mocked(experimentsAPI.get).mockRejectedValueOnce(new APIError(404, 'Not found'));
    renderWithProviders(<ExperimentAuthoring experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.type(screen.getByLabelText(/Name/), ' private draft');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  });
});

it('discards an open metadata draft when the capability is withdrawn', async () => {
  const view = renderWithProviders(<ExperimentAuthoring />);
  await fillCreate();
  auth.capability = false;
  view.rerender(<ExperimentAuthoring />);
  expect(screen.queryByLabelText(/Name/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
  auth.capability = true;
  view.rerender(<ExperimentAuthoring />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'New experiment' }));
  expect(screen.getByLabelText(/Name/)).toHaveValue('');
  expect(experimentsAPI.create).not.toHaveBeenCalled();
});

it('preserves an open draft during unavailable verification and blocks saves until recovery', async () => {
  const view = renderWithProviders(<ExperimentAuthoring />);
  await fillCreate();
  auth.unavailable = true;
  view.rerender(<ExperimentAuthoring />);
  expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  expect(screen.getByRole('button', { name: 'Create planned experiment' })).toBeDisabled();
  expect(experimentsAPI.create).not.toHaveBeenCalled();
  auth.unavailable = false;
  view.rerender(<ExperimentAuthoring />);
  expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  expect(screen.getByRole('button', { name: 'Create planned experiment' })).toBeEnabled();
});
