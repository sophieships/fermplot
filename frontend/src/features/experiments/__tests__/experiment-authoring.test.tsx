import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import type { TestUser } from '@/__tests__/test-auth';
import { useExperiment } from '@/hooks/use-experiment';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { ExperimentAuthoring } from '../components/experiment-authoring';
import {
  command,
  connectionLost,
  refreshCapabilities,
  renderStudy,
  serveCapabilities,
  studyEtag,
} from './api-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const STUDIES = '/api/experiments';
const EDIT = { name: 'Edit metadata' };
const SAVE = { name: 'Save changes' };
const CREATE = { name: 'Create planned experiment' };
const signedInAs: TestUser = {};
const auth = () => signedInAs;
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

let api: ApiFetchStub;
const creates = () => api.requestsTo('post', STUDIES).map(command);
const edits = () => api.requestsTo('patch', STUDY).map(command);

beforeEach(() => {
  Object.assign(signedInAs, { role: 'scientist', scopeKey: 'person:workspace' });
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, experiment);
  api.on('post', STUDIES, receipt);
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
    api.on('post', STUDIES, {
      ...receipt,
      result: { ...receipt.result, kind: 'experiment_move' },
    });
    const { router } = await renderStudy(<ExperimentAuthoring />, { url: '/experiments' });
    const user = await fillCreate();
    const submit = screen.getByRole('button', CREATE);
    await user.click(submit);

    expect(
      await screen.findByText('Your change was saved. Open the experiment list to see the result.')
    ).toBeInTheDocument();
    expect(submit).toBeDisabled();
    expect(api.requestsTo('get', STUDY)).toHaveLength(0);
    expect(router.state.location.href).toBe('/experiments');
  });

  it('retries a lost response with the identical command before fetching detail', async () => {
    api.on('post', STUDIES, inTurn(connectionLost, receipt));
    const { router } = await renderStudy(<ExperimentAuthoring />, { url: '/experiments' });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', CREATE));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    expect(router.history.length).toBe(2);
    const [first, retry] = creates();
    expect(retry).toEqual(first);
    expect(api.requestsTo('get', STUDY)).toHaveLength(1);
  });

  it('retries only the detail fetch after a confirmed receipt', async () => {
    api.on('get', STUDY, inTurn(connectionLost, experiment));
    const { router } = await renderStudy(<ExperimentAuthoring />, { url: '/experiments' });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', CREATE));
    await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    expect(creates()).toHaveLength(1);
    expect(api.requestsTo('get', STUDY)).toHaveLength(2);
  });

  it('keeps reviewed edits and adopts untouched fields from the latest revision', async () => {
    const predecessorId = 'bbbbbbbb-1111-4222-8333-444444444444';
    api.on(
      'patch',
      STUDY,
      inTurn(refusal(412, 'Precondition failed'), {
        ...receipt,
        operation: 'experiment.update',
        status_code: 200,
      })
    );
    api.on('get', STUDY, {
      ...experiment,
      name: 'Remote title',
      objective: 'Compare strategies',
      owner_membership_id: owner.membership_id,
      owner: { ...owner, is_active: false },
      predecessor_id: predecessorId,
      predecessor: { id: predecessorId, name: 'Earlier study', status: 'completed' },
      record_revision: '2',
    });
    await renderStudy(<ExperimentAuthoring experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', EDIT));
    await user.clear(screen.getByLabelText(/Name/));
    await user.type(screen.getByLabelText(/Name/), 'My draft');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', SAVE));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    expect(await screen.findByText('Remote title')).toBeInTheDocument();
    const latestFields = screen.getByText('Remote title').closest('dl')!;
    expect(within(latestFields).getByText('Experiment type')).toBeInTheDocument();
    expect(within(latestFields).getByText('Owner membership ID')).toBeInTheDocument();
    expect(screen.getByLabelText(/Name/)).toHaveValue('My draft');
    expect(screen.getByRole('button', SAVE)).toBeDisabled();
    await user.type(screen.getByLabelText('Description'), 'Added during review');
    await user.click(
      screen.getByRole('button', {
        name: 'Use latest revision and keep my draft',
      })
    );
    expect(screen.getByLabelText('Objective')).toHaveValue('Compare strategies');
    expect(screen.getByText('Alex (inactive)')).toBeVisible();
    expect(screen.getByText('Earlier study')).toBeVisible();
    await user.click(screen.getByRole('button', SAVE));
    await waitFor(() => expect(edits()).toHaveLength(2));
    const [first, reviewed] = edits();
    expect(first.revision).toBe(studyEtag('1'));
    expect(reviewed.body).toEqual({
      name: 'My draft',
      description: 'Added during review',
      change_reason: 'correction',
    });
    expect(reviewed.revision).toBe(studyEtag('2'));
    expect(reviewed.key).not.toBe(first.key);
  });

  it('keeps the draft visible when conflict review loads a completed experiment', async () => {
    function Editor() {
      const { data } = useExperiment(id);
      return data ? <ExperimentAuthoring experiment={data} /> : null;
    }
    api.on(
      'get',
      STUDY,
      inTurn(experiment, {
        ...experiment,
        status: 'completed' as const,
        editable: false,
        record_revision: '2',
      })
    );
    api.on('patch', STUDY, refusal(412, 'Precondition failed'));
    await renderStudy(<Editor />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', EDIT));
    await user.type(screen.getByLabelText(/Name/), ' revised');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', SAVE));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));

    expect(await screen.findByText('Experiment metadata is read-only.')).toBeVisible();
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study revised');
    expect(screen.getByRole('button', SAVE)).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('Completed experiment metadata is read-only.')).toBeVisible();
  });

  it('shows read-only lifecycle reasons and hides authoring below scientist', async () => {
    const view = await renderStudy(
      <ExperimentAuthoring experiment={{ ...experiment, status: 'completed', editable: false }} />,
      { auth }
    );
    expect(screen.getByText(/Completed experiment metadata is read-only/)).toBeInTheDocument();
    signedInAs.role = 'viewer';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
  });

  it('preserves an existing experiment type the editor does not recognize', async () => {
    api.on('patch', STUDY, receipt);
    await renderStudy(
      <ExperimentAuthoring experiment={{ ...experiment, experiment_type: 'adaptive' }} />
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', EDIT));
    expect(screen.getByRole('option', { name: 'Unclassified (existing record)' })).toHaveProperty(
      'selected',
      true
    );
    await user.clear(screen.getByLabelText(/Name/));
    await user.type(screen.getByLabelText(/Name/), 'Renamed study');
    await user.click(screen.getByRole('button', SAVE));
    expect(await screen.findByText('Select a change reason.')).toBeVisible();
    expect(edits()).toHaveLength(0);
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', SAVE));

    await waitFor(() => expect(edits()).toHaveLength(1));
    expect(api.lastRequest('patch', STUDY).body).toEqual({
      name: 'Renamed study',
      change_reason: 'correction',
    });
  });

  it('clears private drafts when the workspace scope changes', async () => {
    const view = await renderStudy(<ExperimentAuthoring />, { auth });
    await fillCreate();
    signedInAs.scopeKey = 'person:another-workspace';
    view.rerender(<ExperimentAuthoring />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'New experiment' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('');
  });
  it('closes an unconfirmed request and recovers the same command when reopened', async () => {
    api.on('post', STUDIES, inTurn(connectionLost, receipt));
    const { router } = await renderStudy(<ExperimentAuthoring />, { url: '/experiments' });
    const user = await fillCreate();
    await user.click(screen.getByRole('button', CREATE));
    await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Recover saved request' }));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
    await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${id}`));
    const [first, retry] = creates();
    expect(retry).toEqual(first);
  });

  it('discards the private draft when a conflict reload loses access', async () => {
    api.on('patch', STUDY, refusal(412, 'Precondition failed'));
    api.on('get', STUDY, refusal(404, 'Not found'));
    await renderStudy(<ExperimentAuthoring experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', EDIT));
    await user.type(screen.getByLabelText(/Name/), ' private draft');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', SAVE));
    await user.click(await screen.findByRole('button', { name: 'Load latest version' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', EDIT));
    expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  });
});

it('discards an open metadata draft when the capability is withdrawn', async () => {
  const view = await renderStudy(<ExperimentAuthoring />);
  await fillCreate();
  serveCapabilities(api, () => false);
  await refreshCapabilities(view.queryClient);
  expect(screen.queryByLabelText(/Name/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
  serveCapabilities(api);
  await refreshCapabilities(view.queryClient);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'New experiment' }));
  expect(screen.getByLabelText(/Name/)).toHaveValue('');
  expect(creates()).toHaveLength(0);
});

it('preserves an open draft during unavailable verification and blocks saves until recovery', async () => {
  const view = await renderStudy(<ExperimentAuthoring />);
  await fillCreate();
  api.on('get', '/api/capabilities', refusal(503, 'Unavailable'));
  await refreshCapabilities(view.queryClient);
  expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  expect(screen.getByRole('button', CREATE)).toBeDisabled();
  expect(creates()).toHaveLength(0);
  serveCapabilities(api);
  await refreshCapabilities(view.queryClient);
  expect(screen.getByLabelText(/Name/)).toHaveValue('Feed study');
  expect(screen.getByRole('button', CREATE)).toBeEnabled();
});
