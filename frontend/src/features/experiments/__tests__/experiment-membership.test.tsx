import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { renderWithProviders } from '@/__tests__/test-utils';
import { experimentAnalysisPlanAPI } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { experimentMembershipAPI } from '@/lib/api/endpoints/experiment-membership';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError, NetworkError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import { ExperimentMove } from '../components/experiment-move';
import { ExperimentRunBinding } from '../components/experiment-run-binding';
import { ExperimentRunUnassign } from '../components/experiment-run-unassign';
import { readMembershipReview } from '../hooks/use-binding-reads';
import { bindingDraft, prepareBindings } from '../lib/binding-drafts';
import { type MoveDraft, prepareMoves } from '../lib/move-drafts';
import { initial, plan } from './analysis-plan-fixtures';

vi.mock(
  '@/lib/api/endpoints/experiment-analysis-plan',
  () =>
    ({ experimentAnalysisPlanAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiment-analysis-plan')
    >
);

vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-membership',
  () =>
    ({
      experimentMembershipAPI: { bind: vi.fn(), unassign: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-membership')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
const signedInAs = { role: 'scientist' } as const;
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
const id = 'ffffffff-1111-4222-8333-444444444444';
const runId = (index: number) => `aaaaaaaa-1111-4222-8333-${String(index).padStart(12, '0')}`;
const unit: PlannedUnit = {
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
};
const experiment: ExperimentDetail = experimentFixture({
  id,
  planned_unit_count: 1,
});
const check: PlannedUnit = {
  ...unit,
  design_role: 'validation',
  sample_role: 'treatment',
  replicate_kind: 'independent',
  confirmation_status: 'awaiting_run',
};
function offerUnits(...units: PlannedUnit[]) {
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units, total: units.length, limit: 20, offset: 0 },
    etag: `"experiment:${id}:1"`,
  });
}
function run(index = 1): RunListItem {
  return {
    timezone: null,
    origin_ts_utc: null,
    origin_kind: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    duration_hours: null,
    id: runId(index),
    name: `Execution ${index}`,
    status: RunStatus.RUNNING,
    data_revision: '0',
    created_at: experiment.created_at,
    experiment_id: null,
    experiment_name: null,
    program: null,
    site: null,
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    campaign: null,
    seed: null,
    tags: null,
  };
}
const receipt: ExperimentReceipt = {
  receipt_id: id,
  idempotency_key: 'test',
  operation: 'experiment.runs.bind',
  status_code: 200,
  committed_at: experiment.created_at,
  result: { kind: 'experiment', id, record_revision: '1', context_revision: '1' },
};
beforeEach(() => {
  vi.clearAllMocks();
  for (const api of [experimentDesignAPI, experimentMembershipAPI, experimentsAPI, runsAPI])
    for (const method of Object.values(api)) vi.mocked(method).mockReset();
  vi.mocked(experimentsAPI.get).mockResolvedValue(experiment);
  vi.mocked(runsAPI.list).mockImplementation(async (params) => ({
    runs: params?.ids ? params.ids.map((identifier) => ({ ...run(), id: identifier })) : [run()],
    total: params?.ids?.length ?? 1,
    limit: params?.limit ?? 20,
    offset: params?.offset ?? 0,
  }));
  vi.mocked(experimentDesignAPI.units).mockImplementation(async (_id, params) => ({
    data: {
      units: params?.unit_ids
        ? params.unit_ids.map((identifier) => ({ ...unit, id: identifier }))
        : [unit],
      total: params?.unit_ids?.length ?? 1,
      limit: params?.limit ?? 20,
      offset: params?.offset ?? 0,
    },
    etag: `"experiment:${id}:1"`,
  }));
  vi.mocked(experimentMembershipAPI.bind).mockResolvedValue(receipt);
  vi.mocked(experimentMembershipAPI.unassign).mockResolvedValue({
    ...receipt,
    operation: 'experiment.runs.unassign',
  });
});
it('requires an explicit destination and role while preserving inherited unit declarations', () => {
  const draft = bindingDraft(run());
  expect(prepareBindings([draft]).ok).toBe(false);
  expect(prepareBindings([{ ...draft, destination: 'new' }]).ok).toBe(false);
  expect(
    prepareBindings([
      { ...draft, destination: 'new', newUnit: { ...draft.newUnit, sample_role: 'control' } },
    ])
  ).toMatchObject({ body: { bindings: [{ unit: { sample_role: 'control' } }] } });
  expect(prepareBindings([{ ...draft, destination: 'existing', unit }])).toMatchObject({
    body: { bindings: [{ run_id: runId(1), unit_id: id }] },
  });
});
it('reviews 500 selected assignments in bounded chunks and rejects a changing study revision', async () => {
  const drafts = Array.from({ length: 500 }, (_, index) => ({
    run: run(index + 1),
    unit: { ...unit, id: runId(index + 1) },
  }));
  const result = await readMembershipReview(id, drafts, new AbortController().signal);
  expect(result.data.runs).toHaveLength(500);
  expect(vi.mocked(runsAPI.list).mock.calls.map((call) => call[0]?.ids?.length)).toEqual([
    150, 150, 150, 50,
  ]);
  expect(
    vi.mocked(experimentDesignAPI.units).mock.calls.map((call) => call[1]?.unit_ids?.length)
  ).toEqual([150, 150, 150, 50]);
  expect(
    vi
      .mocked(experimentDesignAPI.units)
      .mock.calls.every((call) => call[1]?.include_retired && call[1]?.limit === 150)
  ).toBe(true);
  vi.mocked(experimentsAPI.get)
    .mockResolvedValueOnce(experiment)
    .mockResolvedValueOnce({ ...experiment, record_revision: '2' });
  await expect(
    readMembershipReview(id, drafts.slice(0, 1), new AbortController().signal)
  ).rejects.toThrow('experiment changed');
});
it('warns that a new control unit has no planned values before assigning the run', async () => {
  vi.mocked(experimentAnalysisPlanAPI.get).mockResolvedValue({
    etag: `"experiment:${id}:1"`,
    data: {
      ...plan,
      current: {
        ...initial,
        control: {
          status: 'identified',
          factors: [{ factor_id: id, factor_name: 'Feed', value: 'A' }],
        },
      },
    },
  });
  await renderWithProviders(
    <ExperimentRunBinding
      experiment={experiment}
      readOnlyReason={null}
      onPendingChange={vi.fn()}
    />,
    { auth: signedInAs }
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Assign existing runs' }));
  await user.click(await screen.findByRole('button', { name: 'Select Execution 1' }));
  await user.click(screen.getByRole('button', { name: 'Create a new planned unit' }));
  await user.selectOptions(screen.getByRole('combobox', { name: 'Sample role' }), 'control');
  expect(await screen.findByText('Current control · Feed = A')).toBeVisible();
  expect(screen.getByText(/makes the control ambiguous/)).toBeVisible();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Sample role' }), 'treatment');
  expect(screen.queryByText(/makes the control ambiguous/)).not.toBeInTheDocument();
  expect(experimentMembershipAPI.bind).not.toHaveBeenCalled();
});
async function openUnitPicker() {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Assign existing runs' }));
  await user.click(await screen.findByRole('button', { name: 'Select Execution 1' }));
  await user.click(screen.getByRole('button', { name: 'Use existing planned unit' }));
  return user;
}
async function chooseExistingUnit() {
  const user = await openUnitPicker();
  await user.click(await screen.findByRole('button', { name: 'Choose unit Feed slot' }));
  return user;
}
it('allows an ordinary validation unit but disables prediction checks for a running run', async () => {
  offerUnits(check, { ...unit, id: runId(2), design_role: 'validation', label: 'Reserved' });
  await renderWithProviders(
    <ExperimentRunBinding
      experiment={experiment}
      readOnlyReason={null}
      onPendingChange={vi.fn()}
    />,
    { auth: signedInAs }
  );
  await openUnitPicker();
  expect(await screen.findByRole('button', { name: 'Choose unit Feed slot' })).toBeDisabled();
  expect(screen.getByText(/unused draft run created after the prediction/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Choose unit Reserved' })).toBeEnabled();
});
it('offers a draft for an awaiting check and blocks reuse after a stale review', async () => {
  const draft = { ...run(), status: RunStatus.DRAFT };
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [draft], total: 1, offset: 0, limit: 20 });
  offerUnits(check, { ...check, id: runId(2), label: 'Withdrawn', confirmation_status: 'closed' });
  vi.mocked(experimentMembershipAPI.bind).mockRejectedValueOnce(new APIError(412, 'Changed'));
  await renderWithProviders(
    <ExperimentRunBinding
      experiment={experiment}
      readOnlyReason={null}
      onPendingChange={vi.fn()}
    />,
    { auth: signedInAs }
  );
  const user = await chooseExistingUnit();
  expect(screen.getByRole('button', { name: 'Choose unit Withdrawn' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/This experiment changed/);
  expect(vi.mocked(experimentMembershipAPI.bind).mock.calls[0][1]).toEqual({
    bindings: [{ run_id: runId(1), unit_id: id }],
  });
  vi.mocked(experimentsAPI.get).mockResolvedValue({ ...experiment, record_revision: '2' });
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units: [{ ...check, confirmation_status: 'closed' }], total: 1, offset: 0, limit: 200 },
    etag: `"experiment:${id}:2"`,
  });
  await user.click(screen.getByRole('button', { name: 'Load latest assignments' }));
  expect(await screen.findByText(/Chosen unit: Feed slot · Prediction check closed/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Use reviewed revision for my changes' })
  ).toBeDisabled();
});
it('allows a running unhomed run and safely replays the exact saved binding after closing', async () => {
  vi.mocked(experimentMembershipAPI.bind).mockRejectedValueOnce(new NetworkError('Lost response'));
  await renderWithProviders(
    <ExperimentRunBinding
      experiment={experiment}
      readOnlyReason={null}
      onPendingChange={vi.fn()}
    />,
    { auth: signedInAs }
  );
  const user = await chooseExistingUnit();
  expect(vi.mocked(runsAPI.list).mock.calls[0][0]).toMatchObject({
    unassigned: true,
    offset: 0,
    limit: 20,
  });
  expect(vi.mocked(runsAPI.list).mock.calls[0][0]).not.toHaveProperty('search');
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/result could not be confirmed/);
  await user.click(screen.getAllByRole('button', { name: 'Close and recover later' })[0]);
  await user.click(screen.getByRole('button', { name: 'Recover saved run assignments' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved assignments' }));
  await screen.findByText('Run assignments saved.');
  const [first, retry] = vi.mocked(experimentMembershipAPI.bind).mock.calls;
  expect(retry.slice(0, 4)).toEqual(first.slice(0, 4));
  expect(first[1]).toEqual({ bindings: [{ run_id: runId(1), unit_id: id }] });
});
it('preserves a stale binding draft and refuses an occupied latest unit', async () => {
  vi.mocked(experimentMembershipAPI.bind).mockRejectedValueOnce(new APIError(412, 'Changed'));
  await renderWithProviders(
    <ExperimentRunBinding
      experiment={experiment}
      readOnlyReason={null}
      onPendingChange={vi.fn()}
    />,
    { auth: signedInAs }
  );
  const user = await chooseExistingUnit();
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/This experiment changed/);
  vi.mocked(experimentsAPI.get).mockResolvedValue({ ...experiment, record_revision: '2' });
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units: [{ ...unit, current_run_id: runId(2) }], total: 1, offset: 0, limit: 200 },
    etag: `"experiment:${id}:2"`,
  });
  await user.click(screen.getByRole('button', { name: 'Load latest assignments' }));
  expect(
    await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
  ).toBeDisabled();
  expect(screen.getByRole('region', { name: 'Run assignment draft' })).toHaveTextContent(
    'Execution 1'
  );
  expect(experimentMembershipAPI.bind).toHaveBeenCalledTimes(1);
});
async function openUnassignment(closed = vi.fn()) {
  await renderWithProviders(
    <ExperimentRunUnassign
      experiment={experiment}
      run={{ ...run(), status: RunStatus.COMPLETED, experiment_id: id }}
      readOnlyReason={null}
      onClose={closed}
      onPendingChange={vi.fn()}
      onRestoreFocus={vi.fn()}
      onUnassigned={vi.fn()}
    />,
    { auth: signedInAs }
  );
}
it('skips the closure warning for a run on an ordinary unit', async () => {
  offerUnits(
    { ...unit, current_run_id: runId(1) },
    {
      ...check,
      id: runId(3),
      current_run_id: runId(2),
      confirmation_status: 'bound',
    }
  );
  await openUnassignment();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Unassign run' })).toBeEnabled());
  expect(screen.queryByText(/permanently closes/)).toBeNull();
});
it('warns before closing a check and recovers an unassignment without a second command', async () => {
  vi.mocked(experimentMembershipAPI.unassign).mockRejectedValueOnce(
    new NetworkError('Lost response')
  );
  const closed = vi.fn();
  const user = userEvent.setup();
  offerUnits({ ...check, current_run_id: runId(1), confirmation_status: 'bound' });
  await openUnassignment(closed);
  expect(
    await screen.findByText(/Unassigning this run permanently closes its prediction check/)
  ).toBeVisible();
  await user.type(screen.getByLabelText('Reason'), 'Wrong execution assigned during setup');
  await user.click(screen.getByRole('button', { name: 'Unassign run' }));
  await screen.findByText(/result could not be confirmed/);
  await user.click(screen.getByRole('button', { name: 'Close and recover later' }));
  expect(closed).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Recover unassignment of Execution 1' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved unassignment' }));
  await waitFor(() => expect(closed).toHaveBeenCalled());
  const [first, retry] = vi.mocked(experimentMembershipAPI.unassign).mock.calls;
  expect(retry.slice(0, 5)).toEqual(first.slice(0, 5));
  expect(first[2]).toEqual({ reason: 'Wrong execution assigned during setup' });
});
it('rejects a move when the destination closes after the draft was selected', () => {
  const draft: MoveDraft = {
    ...bindingDraft({ ...run(), status: RunStatus.DRAFT }),
    destination: 'existing',
    unit: check,
    experimentId: id,
    experimentName: experiment.name,
    acknowledgeReference: false,
  };
  const review = { parents: [experiment], runs: [draft.run], units: [check], references: {} };
  expect(prepareMoves([draft], 'Assign execution', review).ok).toBe(true);
  expect(
    prepareMoves([draft], 'Assign execution', {
      ...review,
      units: [{ ...check, confirmation_status: 'closed' }],
    })
  ).toMatchObject({ ok: false, errors: [expect.stringContaining('prediction check is closed')] });
});
it('warns before moving a run bound to a prediction check on a later unit page', async () => {
  const outgoing = { ...run(), status: RunStatus.DRAFT, experiment_id: id };
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [outgoing], total: 1, limit: 20, offset: 0 });
  vi.mocked(experimentDesignAPI.units).mockImplementation(async (_id, params) => ({
    data: {
      units: params?.offset
        ? [{ ...check, current_run_id: runId(1), confirmation_status: 'bound' }]
        : Array.from({ length: 200 }, (_, index) => ({ ...unit, id: runId(index + 2) })),
      total: 201,
      offset: params?.offset ?? 0,
      limit: 200,
    },
    etag: `"experiment:${id}:1"`,
  }));
  await renderWithProviders(<ExperimentMove experiment={experiment} />, { auth: signedInAs });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Move runs between experiments' }));
  await user.click(await screen.findByRole('button', { name: 'Select Execution 1' }));
  expect(
    await screen.findByText(/Moving this run permanently closes its prediction check/)
  ).toBeVisible();
});
