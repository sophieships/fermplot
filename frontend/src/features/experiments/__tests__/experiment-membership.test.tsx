import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
import { BindingRunSelection } from '../components/binding-selection';
import { ExperimentMove } from '../components/experiment-move';
import { ExperimentRunBinding } from '../components/experiment-run-binding';
import { ExperimentRunUnassign } from '../components/experiment-run-unassign';
import { readMembershipReview } from '../hooks/use-binding-reads';
import { bindingDraft, prepareBindings } from '../lib/binding-drafts';
import { type MoveDraft, prepareMoves } from '../lib/move-drafts';
import { initial, plan } from './analysis-plan-fixtures';
import { command, connectionLost, renderStudy, serveCapabilities, versioned } from './api-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const UNITS = '/api/experiments/{experiment_id}/design-units';
const BIND = '/api/experiments/{experiment_id}/runs';
const UNASSIGN = '/api/experiments/{experiment_id}/runs/{run_id}/unassign';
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
let api: ApiFetchStub;
function offerUnits(...units: PlannedUnit[]) {
  api.on('get', UNITS, () => versioned({ units, total: units.length, limit: 20, offset: 0 }));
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
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, experiment);
  api.on('get', '/api/runs', ({ query }) => {
    const ids = query.getAll('ids');
    return {
      runs: ids.length ? ids.map((identifier) => ({ ...run(), id: identifier })) : [run()],
      total: ids.length || 1,
      limit: Number(query.get('limit')),
      offset: 0,
    };
  });
  api.on('get', UNITS, ({ query }) => {
    const ids = query.getAll('unit_ids');
    return versioned({
      units: ids.length ? ids.map((identifier) => ({ ...unit, id: identifier })) : [unit],
      total: ids.length || 1,
      limit: Number(query.get('limit')),
      offset: 0,
    });
  });
  api.on('post', BIND, receipt);
  api.on('post', UNASSIGN, { ...receipt, operation: 'experiment.runs.unassign' });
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
  const idCounts = (route: '/api/runs' | typeof UNITS, name: string) =>
    api.requestsTo('get', route).map(({ query }) => query.getAll(name).length);
  expect(idCounts('/api/runs', 'ids')).toEqual([150, 150, 150, 50]);
  expect(idCounts(UNITS, 'unit_ids')).toEqual([150, 150, 150, 50]);
  for (const { query } of api.requestsTo('get', UNITS))
    expect(Object.fromEntries(query)).toMatchObject({ include_retired: 'true', limit: '150' });
  api.on('get', STUDY, inTurn(experiment, { ...experiment, record_revision: '2' }));
  await expect(
    readMembershipReview(id, drafts.slice(0, 1), new AbortController().signal)
  ).rejects.toThrow('experiment changed');
});
it('warns that a new control unit has no planned values before assigning the run', async () => {
  api.on('get', '/api/experiments/{experiment_id}/analysis-plan', () =>
    versioned({
      ...plan,
      current: {
        ...initial,
        control: {
          status: 'identified' as const,
          factors: [{ factor_id: id, factor_name: 'Feed', value: 'A' }],
        },
      },
    })
  );
  await renderStudy(
    <ExperimentRunBinding experiment={experiment} readOnlyReason={null} onPendingChange={vi.fn()} />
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
  expect(api.requestsTo('post', BIND)).toHaveLength(0);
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
  await renderStudy(
    <ExperimentRunBinding experiment={experiment} readOnlyReason={null} onPendingChange={vi.fn()} />
  );
  await openUnitPicker();
  expect(await screen.findByRole('button', { name: 'Choose unit Feed slot' })).toBeDisabled();
  expect(screen.getByText(/unused draft run created after the prediction/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Choose unit Reserved' })).toBeEnabled();
});
it('offers a draft for an awaiting check and blocks reuse after a stale review', async () => {
  const draft = { ...run(), status: RunStatus.DRAFT };
  api.on('get', '/api/runs', { runs: [draft], total: 1, offset: 0, limit: 20 });
  offerUnits(check, { ...check, id: runId(2), label: 'Withdrawn', confirmation_status: 'closed' });
  api.on('post', BIND, inTurn(refusal(412, 'Changed'), receipt));
  await renderStudy(
    <ExperimentRunBinding experiment={experiment} readOnlyReason={null} onPendingChange={vi.fn()} />
  );
  const user = await chooseExistingUnit();
  expect(screen.getByRole('button', { name: 'Choose unit Withdrawn' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/This experiment changed/);
  expect(api.lastRequest('post', BIND).body).toEqual({
    bindings: [{ run_id: runId(1), unit_id: id }],
  });
  api.on('get', STUDY, { ...experiment, record_revision: '2' });
  api.on('get', UNITS, () =>
    versioned(
      {
        units: [{ ...check, confirmation_status: 'closed' as const }],
        total: 1,
        offset: 0,
        limit: 200,
      },
      '2'
    )
  );
  await user.click(screen.getByRole('button', { name: 'Load latest assignments' }));
  expect(await screen.findByText(/Chosen unit: Feed slot · Prediction check closed/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Use reviewed revision for my changes' })
  ).toBeDisabled();
});
it('allows a running unhomed run and safely replays the exact saved binding after closing', async () => {
  api.on('post', BIND, inTurn(connectionLost, receipt));
  await renderStudy(
    <ExperimentRunBinding experiment={experiment} readOnlyReason={null} onPendingChange={vi.fn()} />
  );
  const user = await chooseExistingUnit();
  const [{ query }] = api.requestsTo('get', '/api/runs');
  expect(Object.fromEntries(query)).toMatchObject({ unassigned: 'true', offset: '0', limit: '20' });
  expect(query.has('search')).toBe(false);
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/result could not be confirmed/);
  await user.click(screen.getAllByRole('button', { name: 'Close and recover later' })[0]);
  await user.click(screen.getByRole('button', { name: 'Recover saved run assignments' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved assignments' }));
  await screen.findByText('Run assignments saved.');
  const [first, retry] = api.requestsTo('post', BIND).map(command);
  expect(retry).toEqual(first);
  expect(first.body).toEqual({ bindings: [{ run_id: runId(1), unit_id: id }] });
});
it('preserves a stale binding draft and refuses an occupied latest unit', async () => {
  api.on('post', BIND, inTurn(refusal(412, 'Changed'), receipt));
  await renderStudy(
    <ExperimentRunBinding experiment={experiment} readOnlyReason={null} onPendingChange={vi.fn()} />
  );
  const user = await chooseExistingUnit();
  await user.click(screen.getByRole('button', { name: 'Assign 1 run' }));
  await screen.findByText(/This experiment changed/);
  api.on('get', STUDY, { ...experiment, record_revision: '2' });
  api.on('get', UNITS, () =>
    versioned(
      { units: [{ ...unit, current_run_id: runId(2) }], total: 1, offset: 0, limit: 200 },
      '2'
    )
  );
  await user.click(screen.getByRole('button', { name: 'Load latest assignments' }));
  expect(
    await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
  ).toBeDisabled();
  expect(screen.getByRole('region', { name: 'Run assignment draft' })).toHaveTextContent(
    'Execution 1'
  );
  expect(api.requestsTo('post', BIND)).toHaveLength(1);
});
async function openUnassignment(closed = vi.fn()) {
  await renderStudy(
    <ExperimentRunUnassign
      experiment={experiment}
      run={{ ...run(), status: RunStatus.COMPLETED, experiment_id: id }}
      readOnlyReason={null}
      onClose={closed}
      onPendingChange={vi.fn()}
      onRestoreFocus={vi.fn()}
      onUnassigned={vi.fn()}
    />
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
  api.on(
    'post',
    UNASSIGN,
    inTurn(connectionLost, { ...receipt, operation: 'experiment.runs.unassign' })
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
  const [first, retry] = api.requestsTo('post', UNASSIGN).map(command);
  expect(retry).toEqual(first);
  expect(first.body).toEqual({ reason: 'Wrong execution assigned during setup' });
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
  api.on('get', '/api/runs', { runs: [outgoing], total: 1, limit: 20, offset: 0 });
  api.on('get', UNITS, ({ query }) =>
    versioned({
      units: Number(query.get('offset'))
        ? [{ ...check, current_run_id: runId(1), confirmation_status: 'bound' as const }]
        : Array.from({ length: 200 }, (_, index) => ({ ...unit, id: runId(index + 2) })),
      total: 201,
      offset: Number(query.get('offset')),
      limit: 200,
    })
  );
  await renderStudy(<ExperimentMove experiment={experiment} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Move runs between experiments' }));
  await user.click(await screen.findByRole('button', { name: 'Select Execution 1' }));
  expect(
    await screen.findByText(/Moving this run permanently closes its prediction check/)
  ).toBeVisible();
});

it('notifies once per refused run read and recovers on a later successful read', async () => {
  const api = stubApiFetch();
  api.on('get', '/api/runs', refusal(403, 'Forbidden'));
  const client = createTestQueryClient();
  const onDenied = vi.fn();
  function renderSelection(notify: () => void) {
    return (
      <QueryClientProvider client={client}>
        <TestAuthProvider auth={{ role: 'admin' }}>
          <BindingRunSelection
            selectedIds={[]}
            disabled={false}
            onSelect={vi.fn()}
            onDenied={notify}
          />
        </TestAuthProvider>
      </QueryClientProvider>
    );
  }

  const { rerender } = render(renderSelection(onDenied), { reactStrictMode: true });
  const unavailable = await screen.findByText(/This experiment design is unavailable/);
  expect(unavailable).toBeVisible();
  expect(onDenied).toHaveBeenCalledTimes(1);

  rerender(renderSelection(() => onDenied()));
  expect(onDenied).toHaveBeenCalledTimes(1);

  api.on('get', '/api/runs', { runs: [], total: 0, offset: 0, limit: 20 });
  await act(() => client.refetchQueries());
  expect(await screen.findByText('No unassigned runs are available.')).toBeVisible();
  expect(unavailable).not.toBeInTheDocument();
  expect(onDenied).toHaveBeenCalledTimes(1);

  api.on('get', '/api/runs', refusal(403, 'Forbidden'));
  await act(() => client.refetchQueries());
  expect(await screen.findByText(/This experiment design is unavailable/)).toBeVisible();
  expect(onDenied).toHaveBeenCalledTimes(2);
});
