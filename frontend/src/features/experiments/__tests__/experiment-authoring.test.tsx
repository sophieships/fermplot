import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { renderWithProviders } from '@/__tests__/test-utils';
import { useExperiment } from '@/hooks/use-experiment';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { APIError, NetworkError } from '@/lib/api/errors';
import { ExperimentAuthoring } from '../components/experiment-authoring';

const auth = vi.hoisted(() => ({
  role: 'scientist',
  capability: true,
  unavailable: false,
  scopeKey: 'person:workspace',
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => auth.capability && !auth.unavailable,
    retains: () => auth.capability,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
const signedInAs = () => ({ role: auth.role, scopeKey: auth.scopeKey });
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: {
        create: vi.fn(),
        update: vi.fn(),
        get: vi.fn(),
        owners: vi.fn(),
        facets: vi.fn(),
        list: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
const id = 'ffffffff-1111-4222-8333-444444444444';
const experiment: ExperimentDetail = experimentFixture({
  id,
  name: 'Feed study',
  experiment_type: 'optimization',
});
const owner = {
  membership_id: 'aaaaaaaa-1111-4222-8333-444444444444',
  display_name: 'Alex',
  is_active: true,
};
const receipt: ExperimentReceipt = {
  receipt_id: id,
  operation: 'experiment.create',
  idempotency_key: 'saved-key',
  status_code: 201,
  committed_at: experiment.created_at,
  result: {
    kind: 'experiment',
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
  it('shows a saved confirmation and skips navigation for another create receipt kind', async () => {
    vi.mocked(experimentsAPI.create).mockResolvedValueOnce({
      ...receipt,
      result: { ...receipt.result, kind: 'experiment_move' },
    });
    const { router } = await renderWithProviders(<ExperimentAuthoring />, {
      auth: signedInAs,
      url: '/experiments',
    });
    const user = await fillCreate();
    const submit = screen.getByRole('button', { name: 'Create planned experiment' });
    await user.click(submit);

    expect(
      await screen.findByText('Your change was saved. Open the experiment list to see the result.')
    ).toBeInTheDocument();
    expect(submit).toBeDisabled();
    expect(experimentsAPI.get).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe('/experiments');
  });

  it('avoids loading another result after an edit returns a different receipt kind', async () => {
    vi.mocked(experimentsAPI.update).mockResolvedValueOnce({
      ...receipt,
      operation: 'experiment.update',
      result: { ...receipt.result, kind: 'experiment_move' },
    });
    const { router } = await renderWithProviders(<ExperimentAuthoring experiment={experiment} />, {
      auth: signedInAs,
      url: `/experiments/${experiment.id}`,
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.type(screen.getByLabelText(/Name/), ' revised');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findByText('Your change was saved. Open the experiment list to see the result.')
    ).toBeInTheDocument();
    expect(experimentsAPI.get).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe(`/experiments/${experiment.id}`);
  });

  it('retries a lost response with the identical command before fetching detail', async () => {
    vi.mocked(experimentsAPI.create).mockRejectedValueOnce(new NetworkError('Response lost'));
    const { router } = await renderWithProviders(<ExperimentAuthoring />, {
      auth: signedInAs,
      url: '/experiments',
    });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    expect(router.history.length).toBe(2);
    const [first, retry] = vi.mocked(experimentsAPI.create).mock.calls;
    expect(retry.slice(0, 2)).toEqual(first.slice(0, 2));
    expect(experimentsAPI.get).toHaveBeenCalledTimes(1);
  });

  it('retries only the detail fetch after a confirmed receipt', async () => {
    vi.mocked(experimentsAPI.get).mockRejectedValueOnce(new NetworkError('Read failed'));
    const { router } = await renderWithProviders(<ExperimentAuthoring />, {
      auth: signedInAs,
      url: '/experiments',
    });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    expect(experimentsAPI.create).toHaveBeenCalledTimes(1);
    expect(experimentsAPI.get).toHaveBeenCalledTimes(2);
  });

  it('keeps reviewed edits and adopts untouched fields from the latest revision', async () => {
    const predecessorId = 'bbbbbbbb-1111-4222-8333-444444444444';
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
      objective: 'Compare strategies',
      owner_membership_id: owner.membership_id,
      owner: { ...owner, is_active: false },
      predecessor_id: predecessorId,
      predecessor: { id: predecessorId, name: 'Earlier study', status: 'completed' },
      record_revision: '2',
    });
    await renderWithProviders(<ExperimentAuthoring experiment={experiment} />, {
      auth: signedInAs,
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.clear(screen.getByLabelText(/Name/));
    await user.type(screen.getByLabelText(/Name/), 'My draft');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    expect(await screen.findByText('Remote title')).toBeInTheDocument();
    const latestFields = screen.getByText('Remote title').closest('dl')!;
    expect(within(latestFields).getByText('Experiment type')).toBeInTheDocument();
    expect(within(latestFields).getByText('Owner membership ID')).toBeInTheDocument();
    expect(screen.getByLabelText(/Name/)).toHaveValue('My draft');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    await user.type(screen.getByLabelText('Description'), 'Added during review');
    await user.click(
      screen.getByRole('button', {
        name: 'Use latest revision and keep my draft',
      })
    );
    expect(screen.getByLabelText('Objective')).toHaveValue('Compare strategies');
    expect(screen.getByText('Alex (inactive)')).toBeVisible();
    expect(screen.getByText('Earlier study')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(experimentsAPI.update).toHaveBeenCalledTimes(2));
    const calls = vi.mocked(experimentsAPI.update).mock.calls;
    expect(calls[0][3]).toBe('1');
    expect(calls[1][1]).toEqual({
      name: 'My draft',
      description: 'Added during review',
      change_reason: 'correction',
    });
    expect(calls[1][3]).toBe('2');
    expect(calls[0][2]).not.toBe(calls[1][2]);
  });

  it('drops a reverted edit and preserves explicit clears during conflict review', async () => {
    const initial = {
      ...experiment,
      owner,
      owner_membership_id: owner.membership_id,
      program: 'A',
    };
    vi.mocked(experimentsAPI.update)
      .mockRejectedValueOnce(new APIError(412, 'Precondition failed'))
      .mockResolvedValue(receipt);
    vi.mocked(experimentsAPI.get).mockResolvedValue({
      ...initial,
      name: 'Remote title',
      record_revision: '2',
    });
    await renderWithProviders(<ExperimentAuthoring experiment={initial} />, { auth: signedInAs });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    const name = screen.getByLabelText(/Name/);
    await user.type(name, ' revised');
    await user.click(screen.getByRole('radio', { name: 'Cleanup' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    await user.clear(name);
    await user.type(name, 'Feed study ');
    await user.click(screen.getByRole('button', { name: 'Clear owner' }));
    await user.click(screen.getByRole('button', { name: 'Clear program' }));
    await user.click(screen.getByRole('button', { name: 'Use latest revision and keep my draft' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(vi.mocked(experimentsAPI.update).mock.calls[1][1]).toEqual({
      owner_membership_id: null,
      program: null,
      change_reason: 'cleanup',
    });
  });

  it('keeps the draft visible when conflict review loads a completed experiment', async () => {
    function Editor() {
      const { data } = useExperiment(id);
      return data ? <ExperimentAuthoring experiment={data} /> : null;
    }
    vi.mocked(experimentsAPI.get)
      .mockResolvedValueOnce(experiment)
      .mockResolvedValue({
        ...experiment,
        status: 'completed',
        editable: false,
        record_revision: '2',
      });
    vi.mocked(experimentsAPI.update).mockRejectedValueOnce(
      new APIError(412, 'Precondition failed')
    );
    await renderWithProviders(<Editor />, { auth: signedInAs });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Edit metadata' }));
    await user.type(screen.getByLabelText(/Name/), ' revised');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));

    expect(await screen.findByText('Experiment metadata is read-only.')).toBeVisible();
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study revised');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('Completed experiment metadata is read-only.')).toBeVisible();
  });

  it.each(['__proto__', 'paused'])(
    'cannot accept an unfamiliar refreshed metadata state %s',
    async (status) => {
      vi.mocked(experimentsAPI.update).mockRejectedValueOnce(
        new APIError(412, 'Precondition failed')
      );
      vi.mocked(experimentsAPI.get).mockResolvedValueOnce({
        ...experiment,
        status: status as ExperimentDetail['status'],
        editable: true,
        record_revision: '2',
      });
      await renderWithProviders(<ExperimentAuthoring experiment={experiment} />, {
        auth: signedInAs,
      });
      const user = userEvent.setup();
      await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
      await user.type(screen.getByLabelText(/Name/), ' revised');
      await user.click(screen.getByRole('radio', { name: 'Correction' }));
      await user.click(screen.getByRole('button', { name: 'Save changes' }));
      await user.click(await screen.findByRole('button', { name: 'Load latest version' }));

      expect(
        await screen.findByText('Unknown experiment status. This experiment is read-only.')
      ).toBeVisible();
      const accept = screen.getByRole('button', { name: 'Use latest revision and keep my draft' });
      expect(accept).toBeDisabled();
      await user.click(accept);
      expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
      expect(experimentsAPI.update).toHaveBeenCalledTimes(1);
    }
  );

  it('shows read-only lifecycle reasons and hides authoring below scientist', async () => {
    const view = await renderWithProviders(
      <ExperimentAuthoring experiment={{ ...experiment, status: 'completed', editable: false }} />,
      { auth: signedInAs }
    );
    expect(screen.getByText(/Completed experiment metadata is read-only/)).toBeInTheDocument();
    auth.role = 'viewer';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
  });

  it('shows a neutral read-only reason for a new lifecycle state', async () => {
    const status = 'paused' as ExperimentDetail['status'];
    await renderWithProviders(
      <ExperimentAuthoring experiment={{ ...experiment, status, editable: false }} />,
      { auth: signedInAs }
    );

    expect(screen.getByText('Experiment metadata is read-only.')).toBeInTheDocument();
  });

  it('preserves an existing experiment type the editor does not recognize', async () => {
    vi.mocked(experimentsAPI.update).mockResolvedValueOnce(receipt);
    await renderWithProviders(
      <ExperimentAuthoring experiment={{ ...experiment, experiment_type: 'adaptive' }} />,
      { auth: signedInAs }
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    expect(screen.getByRole('option', { name: 'Unclassified (existing record)' })).toHaveProperty(
      'selected',
      true
    );
    await user.clear(screen.getByLabelText(/Name/));
    await user.type(screen.getByLabelText(/Name/), 'Renamed study');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(experimentsAPI.update).toHaveBeenCalledTimes(1));
    expect(vi.mocked(experimentsAPI.update).mock.calls[0][1]).toEqual({
      name: 'Renamed study',
      change_reason: 'correction',
    });
  });

  it('clears private drafts when the workspace scope changes', async () => {
    const view = await renderWithProviders(<ExperimentAuthoring />, { auth: signedInAs });
    await fillCreate();
    auth.scopeKey = 'person:another-workspace';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'New experiment' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('');
  });
  it('closes an unconfirmed request and recovers the same command when reopened', async () => {
    vi.mocked(experimentsAPI.create).mockRejectedValueOnce(new NetworkError('Response lost'));
    const { router } = await renderWithProviders(<ExperimentAuthoring />, {
      auth: signedInAs,
      url: '/experiments',
    });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Recover saved request' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
    await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    const [first, retry] = vi.mocked(experimentsAPI.create).mock.calls;
    expect(retry.slice(0, 2)).toEqual(first.slice(0, 2));
  });

  it('discards the private draft when a conflict reload loses access', async () => {
    vi.mocked(experimentsAPI.update).mockRejectedValueOnce(
      new APIError(412, 'Precondition failed')
    );
    vi.mocked(experimentsAPI.get).mockRejectedValueOnce(new APIError(404, 'Not found'));
    await renderWithProviders(<ExperimentAuthoring experiment={experiment} />, {
      auth: signedInAs,
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.type(screen.getByLabelText(/Name/), ' private draft');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  });

  it('does not require a change reason on initial creation', async () => {
    await renderWithProviders(<ExperimentAuthoring />, { auth: signedInAs, url: '/experiments' });
    const createUser = await fillCreate();
    expect(screen.queryByRole('radiogroup', { name: /Change reason/ })).not.toBeInTheDocument();
    await createUser.click(screen.getByRole('button', { name: 'Create planned experiment' }));
    await waitFor(() => expect(experimentsAPI.create).toHaveBeenCalledTimes(1));
    expect(vi.mocked(experimentsAPI.create).mock.calls[0][0]).not.toHaveProperty('change_reason');
  });

  it('requires a change reason (and note for Other) when editing an existing experiment', async () => {
    vi.mocked(experimentsAPI.update).mockResolvedValueOnce({
      ...receipt,
      operation: 'experiment.update',
      status_code: 200,
    });
    await renderWithProviders(<ExperimentAuthoring experiment={experiment} />, {
      auth: signedInAs,
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }));
    await user.type(screen.getByLabelText(/Name/), ' updated');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Select a change reason.')).toBeVisible();
    expect(experimentsAPI.update).not.toHaveBeenCalled();

    await user.click(screen.getByRole('radio', { name: 'Other' }));
    const note = screen.getByLabelText('Note (required)');
    expect(note).toBeRequired();
    await user.type(note, '   ');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Enter a note when selecting Other.')).toBeVisible();
    expect(experimentsAPI.update).not.toHaveBeenCalled();

    await user.clear(note);
    await user.type(note, 'Aligned with protocol title');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(experimentsAPI.update).toHaveBeenCalledTimes(1));
    expect(vi.mocked(experimentsAPI.update).mock.calls[0][1]).toEqual({
      name: 'Feed study updated',
      change_reason: 'other',
      change_reason_note: 'Aligned with protocol title',
    });
  });
});

it('discards an open metadata draft when the capability is withdrawn', async () => {
  const view = await renderWithProviders(<ExperimentAuthoring />, { auth: signedInAs });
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
  const view = await renderWithProviders(<ExperimentAuthoring />, { auth: signedInAs });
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
