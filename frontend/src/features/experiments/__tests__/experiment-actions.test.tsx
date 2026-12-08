import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { createTestQueryClient } from '@/__tests__/query-client';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { downloadBlob } from '@/features/runs/lib/export';
import type { CompletionSnapshotDetail } from '@/lib/api/endpoints/experiment-actions';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError, NetworkError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import { CompletionEvidence } from '../components/experiment-completions';
import { ExperimentDesignExport } from '../components/experiment-design-export';
import { ExperimentDuplicate } from '../components/experiment-duplicate';
import { ExperimentLifecycle } from '../components/experiment-lifecycle';
import { ExperimentReferences } from '../components/experiment-references';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { readStudyUnitSelection } from '../hooks/use-study-unit-selection';
import { bindingDraft } from '../lib/binding-drafts';
import { transitionAvailable } from '../lib/lifecycle';
import { type MoveDraft, prepareMoves } from '../lib/move-drafts';

const auth = vi.hoisted(() => ({ scopeKey: 'person:workspace', unavailable: false }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: auth.scopeKey,
    principal: { active_workspace: { role: 'admin' } },
    isSwitching: false,
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => !auth.unavailable,
    retains: () => true,
    refresh: vi.fn(),
    writeUnavailableReason: 'Write availability could not be verified.',
  }),
}));
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: {
        transition: vi.fn(),
        duplicate: vi.fn(),
        references: vi.fn(),
        addReference: vi.fn(),
        removeReference: vi.fn(),
        export: vi.fn(),
        exportCsv: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { get: vi.fn(), owners: vi.fn(), list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
vi.mock('@/features/runs/lib/export', () => ({ downloadBlob: vi.fn() }));
const id = 'ffffffff-1111-4222-8333-444444444444';
const otherId = 'eeeeeeee-1111-4222-8333-444444444444';
const runId = 'aaaaaaaa-1111-4222-8333-444444444444';
const experiment: ExperimentDetail = experimentFixture({
  id,
  name: 'Feed study',
  status: 'active',
  run_count: 1,
  experiment_type: 'optimization',
  planned_unit_count: 1,
  bound_unit_count: 1,
});
const unit = {
  id,
  current_run_id: null,
  label: 'Feed slot',
  position: 1,
  sample_role: 'unclassified',
  design_role: 'unspecified',
  replicate_kind: 'unspecified',
  block_label: null,
  replicate_group: null,
  placement: null,
  note: null,
  retired_at: null,
} satisfies CompletionSnapshotDetail['context']['design_units'][number];
const run: RunListItem = {
  timezone: null,
  origin_ts_utc: null,
  origin_kind: null,
  run_end_ts_utc: null,
  id: runId,
  name: 'Reference run',
  tags: [],
  status: RunStatus.COMPLETED,
  experiment_id: otherId,
  experiment_name: 'Other experiment',
  data_revision: '1',
  created_at: '2026-09-05T00:00:00Z',
  run_start_ts_utc: null,
  duration_hours: null,
  program: null,
  site: null,
  scale_l: null,
  organism: null,
  product: null,
  model_key: null,
  operation_mode: null,
  anomaly_profile: null,
  campaign: null,
  seed: null,
};
const receipt: ExperimentReceipt = {
  receipt_id: id,
  operation: 'experiment.complete',
  idempotency_key: 'test-key',
  status_code: 200,
  committed_at: experiment.created_at,
  result: { kind: 'experiment', id, record_revision: '2', context_revision: '1' },
};
const snapshot: CompletionSnapshotDetail = {
  id,
  experiment_id: id,
  record_revision: '2',
  context_revision: '1',
  conclusion: 'Feed conditions were documented.',
  change_id: id,
  receipt_id: id,
  actor: 'Scientist',
  actor_principal_id: id,
  reason: 'Response definitions are not yet available.',
  digest: 'a'.repeat(64),
  created_at: experiment.created_at,
  response_manifest: { schema_version: 1, availability: 'responses_unavailable', responses: [] },
  effects_captures: [],
  scalar_pins: { pins: [], total: 0, limit: 50, offset: 0 },
  context: {
    schema_version: 1,
    catalogue_epoch: '1',
    experiment: {
      id,
      name: 'Name retained at completion',
      record_revision: '2',
      context_revision: '1',
    },
    design_units: [unit],
    conditions: [
      {
        id,
        unit_id: id,
        factor_id: id,
        factor_version_id: id,
        kind: 'planned',
        value_numeric: '9007199254740993.123456789012345678',
        value_categorical: null,
      },
    ],
    factors: [],
    factor_versions: [
      {
        id,
        factor_id: id,
        name: 'Pinned feed concentration',
        version: 1,
        unit_id: null,
        dimensionless: true,
      },
    ],
    catalogue_units: [],
    runs: [],
  },
};
beforeEach(() => {
  vi.clearAllMocks();
  auth.scopeKey = 'person:workspace';
  auth.unavailable = false;
  for (const api of [experimentsAPI, experimentActionsAPI, experimentDesignAPI, runsAPI])
    for (const method of Object.values(api)) vi.mocked(method).mockReset();
  vi.mocked(experimentsAPI.get).mockImplementation(async (identifier) => ({
    ...experiment,
    id: identifier,
  }));
  vi.mocked(experimentActionsAPI.transition).mockResolvedValue(receipt);
  vi.mocked(experimentActionsAPI.duplicate).mockResolvedValue({
    ...receipt,
    operation: 'experiment.duplicate',
    status_code: 201,
    result: { ...receipt.result, id: otherId },
  });
  vi.mocked(experimentActionsAPI.addReference).mockResolvedValue({
    ...receipt,
    operation: 'experiment.references.add',
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${id}:1"`,
  });
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units: [unit], total: 1, limit: 200, offset: 0 },
    etag: `"experiment:${id}:1"`,
  });
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [run], total: 1, limit: 20, offset: 0 });
});
async function chooseLifecycle(label: string) {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Experiment actions' }));
  await user.click(screen.getByRole('menuitem', { name: label }));
  return user;
}
it('completes on a conclusion alone while the server raises no incomplete evidence', async () => {
  await renderWithProviders(<ExperimentLifecycle experiment={experiment} />);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByLabelText(/Reason for completing/)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(1));
  expect(experimentActionsAPI.transition).toHaveBeenLastCalledWith(
    id,
    { action: 'complete', conclusion: 'Recorded conclusions' },
    expect.any(String),
    '1',
    expect.objectContaining({ signal: expect.any(AbortSignal) })
  );
  expect(transitionAvailable({ ...experiment, status: 'completed' }, 'reopen')).toBe(true);
});
it('offers completion without runs and shows the server refusal', async () => {
  vi.mocked(experimentActionsAPI.transition).mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'completion_requires_home_execution' } })
  );
  await renderWithProviders(<ExperimentLifecycle experiment={{ ...experiment, run_count: 0 }} />);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Nothing ran');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  expect(
    await screen.findByText(/needs at least one run that is not archived/)
  ).toBeInTheDocument();
});
it('classifies a legacy archive with the status it restores to', async () => {
  const legacy = {
    ...experiment,
    status: 'legacy' as const,
    legacy_status: 'old',
    editable: false,
  };
  vi.mocked(experimentsAPI.get).mockResolvedValue(legacy);
  await renderWithProviders(<ExperimentLifecycle experiment={legacy} />);
  const user = await chooseLifecycle('Classify experiment');
  await user.selectOptions(screen.getByLabelText('Historical state'), 'archived');
  expect(screen.queryByLabelText('Conclusion')).toBeNull();
  await user.selectOptions(screen.getByLabelText('Restores to'), 'completed');
  expect(screen.queryByLabelText('Conclusion')).toBeNull();
  await user.type(screen.getByLabelText('Reason'), 'Archive reviewed');
  await user.click(screen.getByRole('button', { name: 'Classify experiment' }));
  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(1));
  expect(vi.mocked(experimentActionsAPI.transition).mock.calls[0][1]).toEqual({
    action: 'classify_legacy',
    reason: 'Archive reviewed',
    target_status: 'archived',
    archived_from_status: 'completed',
  });
});
it('offers an explicit restore state when the archive source state is unknown', async () => {
  await renderWithProviders(
    <ExperimentLifecycle
      experiment={experimentFixture({
        status: 'archived',
        editable: false,
        archived_from_status: 'paused' as ExperimentDetail['archived_from_status'],
      })}
    />
  );
  const user = await chooseLifecycle('Restore experiment');
  expect(screen.getByText('The prior state is unknown.')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Restore as'), 'planned');
  await user.type(screen.getByLabelText('Reason'), 'Revisit study');
  await user.click(screen.getByRole('button', { name: 'Restore experiment' }));

  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(1));
  expect(vi.mocked(experimentActionsAPI.transition).mock.calls[0][1]).toEqual({
    action: 'restore',
    reason: 'Revisit study',
    restore_as: 'planned',
  });
});
it('names every refused reason and resubmits only after an explicit acknowledgement', async () => {
  vi.mocked(experimentActionsAPI.transition).mockRejectedValueOnce(
    new APIError(409, 'Conflict', {
      detail: {
        code: 'completion_acknowledgment_required',
        reasons: ['unexecuted_units', 'stale_response'],
      },
    })
  );
  await renderWithProviders(<ExperimentLifecycle experiment={experiment} />);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  expect(await screen.findByText('planned units were never executed')).toBeInTheDocument();
  expect(screen.getByText('a response is out of date')).toBeInTheDocument();
  await user.type(
    screen.getByLabelText('Reason for completing with incomplete response evidence'),
    'The campaign slot closes today'
  );
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  expect(
    await screen.findByText('Acknowledge the incomplete response evidence listed above.')
  ).toBeInTheDocument();
  expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(2));
  const [, , firstKey] = vi.mocked(experimentActionsAPI.transition).mock.calls[0];
  expect(experimentActionsAPI.transition).toHaveBeenLastCalledWith(
    id,
    {
      action: 'complete',
      conclusion: 'Recorded conclusions',
      acknowledge_incomplete: true,
      reason: 'The campaign slot closes today',
    },
    expect.not.stringMatching(firstKey),
    '1',
    expect.any(Object)
  );
});
it('retries completion with the same request after its Effects inputs change', async () => {
  const transition = vi.mocked(experimentActionsAPI.transition);
  transition.mockRejectedValueOnce(
    new APIError(409, 'Conflict', { detail: { code: 'inputs_changed' } })
  );
  await renderWithProviders(<ExperimentLifecycle experiment={experiment} />);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await screen.findByText('The data changed. Retry the save.');
  const [target, body, key, revision] = transition.mock.calls[0];
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  expect(transition).toHaveBeenLastCalledWith(target, body, key, revision, expect.any(Object));
});
it('replays an uncertain lifecycle command exactly and preserves the draft during unavailable discovery', async () => {
  vi.mocked(experimentActionsAPI.transition).mockRejectedValueOnce(
    new NetworkError('Lost response')
  );
  const view = await renderWithProviders(<ExperimentLifecycle experiment={experiment} />);
  const user = await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'Retain completed development work');
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await screen.findByRole('button', { name: 'Retry saved request' });
  const [target, body, key, revision] = vi.mocked(experimentActionsAPI.transition).mock.lastCall!;
  auth.unavailable = true;
  view.rerender(<ExperimentLifecycle experiment={experiment} />);
  expect(screen.getByLabelText('Reason')).toHaveValue('Retain completed development work');
  expect(screen.getByRole('button', { name: 'Retry saved request' })).toBeDisabled();
  auth.unavailable = false;
  view.rerender(<ExperimentLifecycle experiment={experiment} />);
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(2));
  expect(experimentActionsAPI.transition).toHaveBeenLastCalledWith(
    target,
    body,
    key,
    revision,
    expect.any(Object)
  );
});
it('requires deliberate revision review after a conflict and clears scope-private action drafts', async () => {
  vi.mocked(experimentActionsAPI.transition).mockRejectedValueOnce(new APIError(412, 'Changed'));
  vi.mocked(experimentsAPI.get).mockResolvedValue({
    ...experiment,
    name: 'Updated study',
    record_revision: '2',
  });
  const view = await renderWithProviders(<ExperimentLifecycle experiment={experiment} />);
  const user = await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'My retained reason');
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await user.click(await screen.findByRole('button', { name: 'Load latest experiments' }));
  await screen.findByText('Updated study');
  expect(screen.getByLabelText('Reason')).toHaveValue('My retained reason');
  expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button', { name: 'Use reviewed revisions for my changes' }));
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await waitFor(() => expect(experimentActionsAPI.transition).toHaveBeenCalledTimes(2));
  expect(experimentActionsAPI.transition).toHaveBeenLastCalledWith(
    id,
    expect.objectContaining({ reason: 'My retained reason' }),
    expect.any(String),
    '2',
    expect.any(Object)
  );
  await waitFor(() => expect(screen.queryByLabelText('Reason')).not.toBeInTheDocument());
  await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'Private draft');
  auth.scopeKey = 'person:another-workspace';
  view.rerender(<ExperimentLifecycle experiment={experiment} />);
  expect(screen.queryByLabelText('Reason')).not.toBeInTheDocument();
});
it('adds separately labeled references with an explicit display order', async () => {
  await renderWithProviders(<ExperimentReferences experiment={experiment} active />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Add reference run' }));
  await user.click(await screen.findByRole('button', { name: 'Select Reference run' }));
  await user.type(screen.getByLabelText('Reference label'), 'Historical control evidence');
  await user.type(screen.getByLabelText('Order'), '2');
  await user.click(screen.getByRole('button', { name: 'Add reference' }));
  await waitFor(() => expect(experimentActionsAPI.addReference).toHaveBeenCalledTimes(1));
  expect(experimentActionsAPI.addReference).toHaveBeenLastCalledWith(
    id,
    {
      run_id: runId,
      label: 'Historical control evidence',
      position: 2,
    },
    expect.any(String),
    '1',
    expect.any(Object)
  );
});
it('says why Add reference run is unavailable at the reference limit', async () => {
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 12, limit: 20, offset: 0 },
    etag: `"experiment:${id}:1"`,
  });
  await renderWithProviders(<ExperimentReferences experiment={experiment} active />);
  await waitFor(() =>
    expect(screen.getByRole('region', { name: 'Reference runs' })).toHaveTextContent(
      'An experiment can have at most 12 active references. Remove one to add another.'
    )
  );
  expect(screen.getByRole('button', { name: 'Add reference run' })).toBeDisabled();
});
it('names what a follow-up copies and what stays with the source', async () => {
  await renderWithProviders(<ExperimentDuplicate experiment={experiment} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  const scope = screen.getByTestId('follow-up-scope');
  expect(scope).toHaveTextContent(
    'planned units, their placements, factors and planned conditions are copied under new ids'
  );
  expect(scope).toHaveTextContent(
    'observations, response definitions, completion history and conclusions are not copied'
  );
});
it('duplicates planned units only after explicit legacy role classification and reference choice', async () => {
  const { router } = await renderWithProviders(<ExperimentDuplicate experiment={experiment} />, {
    url: `/experiments/${id}`,
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');
  await user.selectOptions(await screen.findByLabelText('Feed slot'), 'control');
  await user.click(screen.getByRole('button', { name: 'Create planned follow-up' }));
  await waitFor(() => expect(experimentActionsAPI.duplicate).toHaveBeenCalledTimes(1));
  expect(experimentActionsAPI.duplicate).toHaveBeenLastCalledWith(
    id,
    {
      name: 'Next feed study',
      experiment_type: 'optimization',
      unit_ids: null,
      sample_role_overrides: { [id]: 'control' },
      copy_references: false,
      owner_membership_id: null,
    },
    expect.any(String),
    '1',
    expect.any(Object)
  );
  await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${otherId}`));
  expect(router.history.length).toBe(2);
});
it('requires the complete parent map and explicit reference removal for atomic moves', () => {
  const destination = { ...experiment, id: otherId };
  const draft: MoveDraft = {
    ...bindingDraft({ ...run, experiment_id: id }),
    destination: 'existing',
    unit: { ...unit, id: otherId },
    experimentId: otherId,
    experimentName: 'Destination',
    acknowledgeReference: false,
  };
  const reference = {
    id,
    run_id: runId,
    run_name: run.name,
    run_status: RunStatus.COMPLETED,
    label: 'Reference',
    position: 1,
    added_at: experiment.created_at,
    added_change_id: id,
    removed_at: null,
    removed_change_id: null,
    historical: false,
  };
  const review = {
    parents: [experiment, destination],
    runs: [{ ...run, experiment_id: id }],
    units: [draft.unit!],
    references: { [otherId]: [reference] },
  };
  expect(prepareMoves([draft], 'Correct home', review).ok).toBe(false);
  const prepared = prepareMoves([{ ...draft, acknowledgeReference: true }], 'Correct home', review);
  expect(prepared).toMatchObject({
    ok: true,
    body: {
      expected_revisions: { [id]: '1', [otherId]: '1' },
      moves: [
        {
          expected_home_experiment_id: id,
          experiment_id: otherId,
          unit_id: otherId,
          acknowledge_reference_removal: true,
        },
      ],
    },
  });
  expect(
    prepareMoves([{ ...draft, acknowledgeReference: true }], 'Correct home', {
      ...review,
      runs: [{ ...run, experiment_id: null }],
    }).ok
  ).toBe(false);
});
it('loads all chosen units in bounded pages without accepting a mixed-revision selection', async () => {
  vi.mocked(experimentDesignAPI.units).mockImplementation(async (_id, params) => ({
    data: {
      units: Array.from({ length: params?.offset === 0 ? 200 : 1 }, () => unit),
      total: 201,
      limit: 200,
      offset: params?.offset ?? 0,
    },
    etag: `"experiment:${id}:${params?.offset === 0 ? '1' : '2'}"`,
  }));
  await expect(readStudyUnitSelection(id, null, new AbortController().signal)).rejects.toThrow(
    'changed'
  );
  expect(vi.mocked(experimentDesignAPI.units).mock.calls.map((call) => call[1]?.offset)).toEqual([
    0, 200,
  ]);
});
it('exports an explicit historical source and exposes bounded selection metadata', async () => {
  const manifest: Awaited<ReturnType<typeof experimentActionsAPI.export>> = {
    schema_version: 1,
    representation: 'experiment_design',
    source: {
      kind: 'completion_snapshot',
      experiment_id: id,
      record_revision: '2',
      context_revision: '1',
      completion_snapshot_id: id,
    },
    selection: {
      mode: 'page',
      unit_ids: [id],
      total_units: 205,
      selected_units: 50,
      limit: 50,
      offset: 0,
      has_more: true,
      include_retired: false,
    },
    context: snapshot.context,
    response_manifest: snapshot.response_manifest,
    completion: { id },
  };
  vi.mocked(experimentActionsAPI.export).mockResolvedValue(manifest);
  await renderWithProviders(<ExperimentDesignExport experimentId={id} snapshot={snapshot} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export retained design' }));
  expect(screen.getByText(/Downloads up to 50 units/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));
  await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1));
  expect(experimentActionsAPI.export).toHaveBeenLastCalledWith(
    id,
    {
      completion_snapshot_id: id,
      include_retired: false,
      limit: 50,
      offset: 0,
    },
    expect.any(Object)
  );
  expect(await screen.findByText(/Downloaded 50 of 205 units/)).toHaveTextContent(
    'More units remain outside this selection'
  );
});
it('shows completion names and exact pinned condition decimals from retained evidence', async () => {
  await renderWithProviders(
    <CompletionEvidence
      snapshot={snapshot}
      pinsLoading={false}
      onPinOffsetChange={vi.fn()}
      onDenied={vi.fn()}
    />
  );
  expect(screen.getByText(/Design retained as Name retained at completion/)).toBeInTheDocument();
  expect(screen.getByText('Pinned feed concentration')).toBeInTheDocument();
  expect(screen.getByText('9007199254740993.123456789012345678')).toBeInTheDocument();
  expect(experimentsAPI.get).not.toHaveBeenCalled();
});

it('sends one action when the same render submits twice', async () => {
  let resolve!: (value: typeof receipt) => void;
  const write = vi.fn(
    () =>
      new Promise<typeof receipt>((done) => {
        resolve = done;
      })
  );
  const client = createTestQueryClient();
  const { result } = renderHook(
    () => useExperimentAction({ allowed: true, write, onDenied: vi.fn() }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
  const submit = result.current.submit;
  let submission!: Promise<unknown>;
  act(() => {
    submission = submit({ action: 'complete' }, { [id]: '1' });
    void submit({ action: 'complete' }, { [id]: '1' });
  });
  expect(write).toHaveBeenCalledTimes(1);
  await act(async () => {
    resolve(receipt);
    await submission;
  });
  expect(result.current.busy).toBe(false);
});
