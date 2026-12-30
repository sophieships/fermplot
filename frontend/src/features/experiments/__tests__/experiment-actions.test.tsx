import { act, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseDefinition } from '@/__tests__/fixtures/response';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { ReferenceRun } from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import { RunStatus } from '@/lib/run-status';
import { ExperimentLifecycle } from '../components/experiment-lifecycle';
import { ExperimentReferences } from '../components/experiment-references';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { bindingDraft } from '../lib/binding-drafts';
import { transitionAvailable } from '../lib/lifecycle';
import { type MoveDraft, prepareMoves } from '../lib/move-drafts';
import {
  command,
  connectionLost,
  plannedUnit,
  refreshCapabilities,
  renderStudy,
  serveCapabilities,
  studyEtag,
  versioned,
} from './api-fixtures';
import {
  cell,
  preparedResponse,
  run as preparedRun,
  scalarResult,
  study,
} from './study-results-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const TRANSITIONS = '/api/experiments/{experiment_id}/transitions';
const REFERENCES = '/api/experiments/{experiment_id}/reference-runs';
const REMOVE = '/api/experiments/{experiment_id}/reference-runs/{run_id}/remove';
const RESPONSES = '/api/experiments/{experiment_id}/responses';
const MATRIX = '/api/experiments/{experiment_id}/matrix';
const admin = { auth: { role: 'admin' } } as const;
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

const interval: ReferenceRun = {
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
const replacement: ReferenceRun = {
  ...interval,
  id: otherId,
  added_change_id: otherId,
  label: 'Replacement',
};
const noReferences = { references: [], total: 0, limit: 20, offset: 0 };
let api: ApiFetchStub;
const transitions = () => api.requestsTo('post', TRANSITIONS).map(command);

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, ({ pathParams }) => ({ ...experiment, id: pathParams.experiment_id }));
  api.on('get', '/api/experiments/owners', { owners: [], total: 0, limit: 20, offset: 0 });
  api.on('post', TRANSITIONS, receipt);
  api.on('post', REFERENCES, { ...receipt, operation: 'experiment.references.add' });
  api.on('get', REFERENCES, () => versioned(noReferences));
  api.on('get', '/api/runs', { runs: [run], total: 1, limit: 20, offset: 0 });
});

async function chooseLifecycle(label: string) {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Experiment actions' }));
  await user.click(screen.getByRole('menuitem', { name: label }));
  return user;
}
it('completes on a conclusion alone while the server raises no incomplete evidence', async () => {
  await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByLabelText(/Reason for completing/)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(1));
  expect(transitions()[0]).toEqual({
    path: `/api/experiments/${id}/transitions`,
    body: { action: 'complete', conclusion: 'Recorded conclusions' },
    key: expect.stringMatching(/^ui-/),
    revision: studyEtag('1'),
  });
  expect(transitionAvailable({ ...experiment, status: 'completed' }, 'reopen')).toBe(true);
});

it('aborts a pending transition when the page closes', async () => {
  api.on('post', TRANSITIONS, () => new Promise<never>(() => {}));
  const view = await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(1));
  const { signal } = api.lastRequest('post', TRANSITIONS);
  expect(signal?.aborted).toBe(false);
  view.unmount();
  expect(signal?.aborted).toBe(true);
});

it('offers completion without runs and shows the server refusal', async () => {
  api.on(
    'post',
    TRANSITIONS,
    inTurn(refusal(409, { code: 'completion_requires_home_execution' }), receipt)
  );
  await renderStudy(<ExperimentLifecycle experiment={{ ...experiment, run_count: 0 }} />, {
    ...admin,
  });
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Nothing ran');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  expect(
    await screen.findByText(/needs at least one run that is not archived/)
  ).toBeInTheDocument();
});

it('offers an explicit restore state when the archive source state is unknown', async () => {
  await renderStudy(
    <ExperimentLifecycle
      experiment={experimentFixture({
        status: 'archived',
        editable: false,
        archived_from_status: 'paused' as ExperimentDetail['archived_from_status'],
      })}
    />,
    admin
  );
  const user = await chooseLifecycle('Restore experiment');
  expect(screen.getByText('The prior state is unknown.')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Restore as'), 'planned');
  await user.type(screen.getByLabelText('Reason'), 'Revisit study');
  await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
  await user.click(screen.getByRole('button', { name: 'Restore experiment' }));

  await waitFor(() => expect(transitions()).toHaveLength(1));
  expect(transitions()[0].body).toEqual({
    action: 'restore',
    reason: 'Revisit study',
    restore_as: 'planned',
    change_reason: 'protocol_update',
  });
});

it('names every refused reason and resubmits only after an explicit acknowledgement', async () => {
  api.on(
    'post',
    TRANSITIONS,
    inTurn(
      refusal(409, {
        code: 'completion_acknowledgment_required',
        reasons: ['unexecuted_units', 'stale_response'],
      }),
      receipt
    )
  );
  await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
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
  expect(transitions()).toHaveLength(1);
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(2));
  const [refused, acknowledged] = transitions();
  expect(acknowledged.body).toEqual({
    action: 'complete',
    conclusion: 'Recorded conclusions',
    acknowledge_incomplete: true,
    reason: 'The campaign slot closes today',
  });
  expect(acknowledged.key).not.toBe(refused.key);
  expect(acknowledged.revision).toBe(studyEtag('1'));
});

it('retries completion with the same request after its Effects inputs change', async () => {
  api.on('post', TRANSITIONS, inTurn(refusal(409, { code: 'inputs_changed' }), receipt));
  await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await screen.findByText('The data changed. Retry the save.');
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  await waitFor(() => expect(transitions()).toHaveLength(2));
  const [first, retry] = transitions();
  expect(retry).toEqual(first);
});

it('replays an uncertain lifecycle command exactly and preserves the draft during unavailable discovery', async () => {
  api.on('post', TRANSITIONS, inTurn(connectionLost, receipt));
  const view = await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'Retain completed development work');
  await user.click(screen.getByRole('radio', { name: 'Cleanup' }));
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await screen.findByRole('button', { name: 'Retry saved request' });
  api.on('get', '/api/capabilities', refusal(503, 'Unavailable'));
  await refreshCapabilities(view.queryClient);
  expect(screen.getByLabelText('Reason')).toHaveValue('Retain completed development work');
  expect(screen.getByRole('button', { name: 'Retry saved request' })).toBeDisabled();
  serveCapabilities(api);
  await refreshCapabilities(view.queryClient);
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  await waitFor(() => expect(transitions()).toHaveLength(2));
  const [first, retry] = transitions();
  expect(retry).toEqual(first);
});

it('requires deliberate revision review after a conflict and clears scope-private action drafts', async () => {
  const signedInAs = { role: 'admin' as const, scopeKey: 'person:workspace' };
  api.on('post', TRANSITIONS, inTurn(refusal(412, 'Changed'), receipt));
  api.on('get', STUDY, {
    ...experiment,
    name: 'Updated study',
    record_revision: '2',
  });
  const view = await renderStudy(<ExperimentLifecycle experiment={experiment} />, {
    auth: () => signedInAs,
  });
  const user = await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'My retained reason');
  await user.click(screen.getByRole('radio', { name: 'Other' }));
  await user.type(screen.getByLabelText('Note (required)'), 'Campaign concluded');
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await user.click(await screen.findByRole('button', { name: 'Load latest experiments' }));
  await screen.findByText('Updated study');
  expect(screen.getByLabelText('Reason')).toHaveValue('My retained reason');
  expect(transitions()).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: 'Use reviewed revisions for my changes' }));
  await user.click(screen.getByRole('button', { name: 'Archive experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(2));
  expect(transitions()[1]).toMatchObject({
    body: {
      reason: 'My retained reason',
      change_reason: 'other',
      change_reason_note: 'Campaign concluded',
    },
    revision: studyEtag('2'),
  });
  await waitFor(() => expect(screen.queryByLabelText('Reason')).not.toBeInTheDocument());
  await chooseLifecycle('Archive experiment');
  await user.type(screen.getByLabelText('Reason'), 'Private draft');
  signedInAs.scopeKey = 'person:another-workspace';
  view.rerender(<ExperimentLifecycle experiment={experiment} />);
  expect(screen.queryByLabelText('Reason')).not.toBeInTheDocument();
});

/** Serves one revision of the study. Like the server, the matrix defaults to four responses. */
function serveRevision(
  record_revision: string,
  latest: Partial<PreparedStudy>,
  secondPage: PreparedStudy['rows'] = []
) {
  const full = study({ record_revision, ...latest });
  api.on('get', STUDY, { ...experiment, record_revision });
  api.on('get', REFERENCES, () => versioned(noReferences, record_revision));
  api.on('get', RESPONSES, () =>
    versioned(
      {
        responses: full.responses.map(({ id }) => responseDefinition({ id })),
        total: full.responses.length,
        limit: 50,
        offset: 0,
      },
      record_revision
    )
  );
  api.on('get', MATRIX, ({ query }) => {
    const selected = query.getAll('response_ids');
    const responses = selected.length
      ? full.responses.filter(({ id }) => selected.includes(id))
      : full.responses.slice(0, 4);
    const shown = new Set(responses.map(({ id }) => id));
    const rows = query.get('offset') === '0' ? full.rows : secondPage;
    return {
      ...full,
      responses,
      rows: rows.map((row) => ({
        ...row,
        cells: row.cells.filter((item) => shown.has(item.response_id)),
      })),
    };
  });
}
async function loadLatest(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Load latest experiments' }));
  return screen.findByRole('button', { name: 'Use reviewed revisions for my changes' });
}
/** Acknowledges one reviewed warning, meets a 412, then loads revision 2 with `latest` evidence. */
async function conflictAfterAcknowledging(
  latest: Partial<PreparedStudy>,
  secondPage?: PreparedStudy['rows']
) {
  api.on(
    'post',
    TRANSITIONS,
    inTurn(
      refusal(409, {
        code: 'completion_acknowledgment_required',
        reasons: ['no_response_definitions'],
      }),
      refusal(412, 'Changed'),
      receipt
    )
  );
  serveRevision('2', latest, secondPage);
  await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await user.click(await screen.findByRole('checkbox'));
  await user.type(screen.getByLabelText(/Reason for completing/), 'Exploratory study');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  return { user, accept: await loadLatest(user) };
}
const totals = (unexecuted_units: number) => ({ ...study().totals, unexecuted_units });

it('requires a new acknowledgment when a conflict adds a completion warning', async () => {
  const { user, accept } = await conflictAfterAcknowledging({
    responses: [],
    rows: [],
    totals: totals(1),
  });
  expect(
    await screen.findByText('New warning: planned units were never executed')
  ).toBeInTheDocument();
  expect(accept).toBeDisabled();
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  expect(screen.getByRole('button', { name: 'Complete experiment' })).toBeDisabled();
  expect(transitions()).toHaveLength(2);

  await user.click(screen.getByRole('checkbox'));
  const reason = screen.getByLabelText(/Reason for completing/);
  await user.clear(reason);
  await user.type(reason, 'The last unit was cancelled');
  await user.click(accept);
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(3));
  expect(transitions()[2]).toMatchObject({
    body: {
      action: 'complete',
      conclusion: 'Recorded conclusions',
      acknowledge_incomplete: true,
      reason: 'The last unit was cancelled',
    },
    revision: studyEtag('2'),
  });
  await waitFor(() => expect(screen.queryByLabelText('Conclusion')).not.toBeInTheDocument());
});

it('keeps the acknowledgment when a conflict leaves the completion warnings unchanged', async () => {
  const { user, accept } = await conflictAfterAcknowledging({
    responses: [],
    rows: [],
    totals: totals(0),
  });
  await waitFor(() => expect(accept).toBeEnabled());
  expect(screen.getByRole('checkbox')).toBeChecked();
  await user.click(accept);
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(3));
  const [, conflicted, retried] = transitions();
  expect(retried.body).toEqual(conflicted.body);
  expect(retried.body).toMatchObject({
    acknowledge_incomplete: true,
    reason: 'Exploratory study',
  });
  expect(retried.key).not.toBe(conflicted.key);
  expect(retried.revision).toBe(studyEtag('2'));
});

it('lists every response warning found after a conflict', async () => {
  const { accept } = await conflictAfterAcknowledging({
    totals: totals(0),
    rows: [
      preparedRun({
        cells: [
          cell({ freshness: 'stale' }),
          cell({ freshness: 'uncomputed', scalar: null }),
          cell({ freshness: 'unavailable', scalar: null }),
          cell({ scalar: { ...scalarResult(), outcome: 'missing', value: null } }),
        ],
      }),
    ],
  });
  await screen.findByText('Resolved warning: this experiment has no response definitions');
  expect(screen.getAllByText(/^New warning: /).map((item) => item.textContent)).toEqual([
    'New warning: a response produced no numeric value',
    'New warning: a response is out of date',
    'New warning: a response’s stored result can no longer be read',
    'New warning: a response has not been computed',
  ]);
  expect(accept).toBeDisabled();
});

it('finds a completion warning past the first page of runs', async () => {
  const { accept } = await conflictAfterAcknowledging(
    { totals: { ...totals(0), runs: 201 }, rows: [preparedRun()] },
    [preparedRun({ cells: [cell({ freshness: 'stale' })] })]
  );
  expect(await screen.findByText('New warning: a response is out of date')).toBeInTheDocument();
  expect(accept).toBeDisabled();
});

it('finds a completion warning on the fifth active response', async () => {
  const responses = [1, 2, 3, 4, 5].map((position) => ({
    ...preparedResponse,
    id: `eeeeeee${position}-1111-4222-8333-444444444444`,
    position,
  }));
  const cells = responses.map(({ id, position }) =>
    cell({
      response_id: id,
      ...(position === 5 ? { freshness: 'uncomputed' as const, scalar: null } : {}),
    })
  );
  const { accept } = await conflictAfterAcknowledging({
    totals: totals(0),
    responses,
    rows: [preparedRun({ cells })],
  });
  expect(
    await screen.findByText('New warning: a response has not been computed')
  ).toBeInTheDocument();
  expect(accept).toBeDisabled();
});

it('reviews the first completion warning when it arrives with a conflict', async () => {
  api.on('post', TRANSITIONS, inTurn(refusal(412, 'Changed'), receipt));
  serveRevision('2', { totals: totals(1) });
  await renderStudy(<ExperimentLifecycle experiment={experiment} />, admin);
  const user = await chooseLifecycle('Complete experiment');
  await user.type(screen.getByLabelText('Conclusion'), 'Recorded conclusions');
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  const accept = await loadLatest(user);
  expect(
    await screen.findByText('New warning: planned units were never executed')
  ).toBeInTheDocument();
  expect(accept).toBeDisabled();
  expect(screen.getByRole('checkbox')).not.toBeChecked();

  await user.click(screen.getByRole('checkbox'));
  await user.type(screen.getByLabelText(/Reason for completing/), 'The last unit was cancelled');
  await user.click(accept);
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(2));
  expect(transitions()[1]).toMatchObject({
    body: { acknowledge_incomplete: true, reason: 'The last unit was cancelled' },
    revision: studyEtag('2'),
  });
});

it('keeps a superseded acknowledgment cleared when the original warnings return', async () => {
  const original = { responses: [], rows: [], totals: totals(0) };
  const { user } = await conflictAfterAcknowledging({ ...original, totals: totals(1) });
  await screen.findByText('New warning: planned units were never executed');
  serveRevision('3', original);
  const accept = await loadLatest(user);
  expect(
    await screen.findByText('Resolved warning: planned units were never executed')
  ).toBeInTheDocument();
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  expect(accept).toBeDisabled();
  await user.click(screen.getByRole('checkbox'));
  expect(accept).toBeEnabled();
});

it('drops the acknowledgment when a conflict resolves every completion warning', async () => {
  const { user, accept } = await conflictAfterAcknowledging({ totals: totals(0) });
  await waitFor(() => expect(accept).toBeEnabled());
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  await user.click(accept);
  await user.click(screen.getByRole('button', { name: 'Complete experiment' }));
  await waitFor(() => expect(transitions()).toHaveLength(3));
  expect(transitions()[2].body).toEqual({
    action: 'complete',
    conclusion: 'Recorded conclusions',
  });
});

it('blocks acceptance while the warnings come from another revision', async () => {
  const { accept } = await conflictAfterAcknowledging({ record_revision: '3' });
  expect(
    await screen.findByText(/changed while its completion warnings were loading/)
  ).toBeInTheDocument();
  expect(accept).toBeDisabled();
});

it('adds separately labeled references with an explicit display order', async () => {
  await renderStudy(<ExperimentReferences experiment={experiment} active />, admin);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Add reference run' }));
  await user.click(await screen.findByRole('button', { name: 'Select Reference run' }));
  await user.type(screen.getByLabelText('Reference label'), 'Historical control evidence');
  await user.type(screen.getByLabelText('Order'), '2');
  await user.click(screen.getByRole('button', { name: 'Add reference' }));
  await waitFor(() => expect(api.requestsTo('post', REFERENCES)).toHaveLength(1));
  expect(command(api.lastRequest('post', REFERENCES))).toEqual({
    path: `/api/experiments/${id}/reference-runs`,
    key: expect.stringMatching(/^ui-/),
    body: { run_id: runId, label: 'Historical control evidence', position: 2 },
    revision: studyEtag('1'),
  });
});

/** Like the server, removal closes whichever interval of the run is active at the matched revision. */
function serveReferences() {
  const server = { revision: '1', active: [interval] };
  api.on('get', STUDY, () => ({ ...experiment, record_revision: server.revision }));
  api.on('get', REFERENCES, () =>
    versioned(
      { references: server.active, total: server.active.length, limit: 20, offset: 0 },
      server.revision
    )
  );
  api.on('post', REMOVE, ({ headers, pathParams }) => {
    if (headers.get('If-Match') !== studyEtag(server.revision)) return refusal(412, 'Changed');
    server.active = server.active.filter((item) => item.run_id !== pathParams.run_id);
    server.revision = String(Number(server.revision) + 1);
    return { ...receipt, operation: 'experiment.references.remove' };
  });
  return server;
}
const removals = () => api.requestsTo('post', REMOVE).map(command);
async function openRemoval() {
  const server = serveReferences();
  const view = await renderStudy(<ExperimentReferences experiment={experiment} active />, admin);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Remove reference Reference' }));
  return { server, user, view };
}

it('removes the reviewed reference', async () => {
  const { server, user } = await openRemoval();
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  expect(await screen.findByText('No active reference runs.')).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(server.active).toEqual([]);
  expect(removals()).toEqual([
    {
      path: `/api/experiments/${id}/reference-runs/${runId}/remove`,
      body: {},
      key: expect.stringMatching(/^ui-/),
      revision: studyEtag('1'),
    },
  ]);
});

it('replays a reference removal whose response was lost', async () => {
  const { user } = await openRemoval();
  api.on(
    'post',
    REMOVE,
    inTurn(connectionLost, { ...receipt, operation: 'experiment.references.remove' })
  );
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  await user.click(await screen.findByRole('button', { name: 'Retry saved request' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const [first, retry] = removals();
  expect(retry).toEqual(first);
});

it('removes the same reference interval after reviewing a newer revision', async () => {
  const { server, user } = await openRemoval();
  server.revision = '2';
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  const accept = await loadLatest(user);
  await waitFor(() => expect(accept).toBeEnabled());
  await user.click(accept);
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(server.active).toEqual([]);
  const [conflicted, retried] = removals();
  expect(retried.revision).toBe(studyEtag('2'));
  expect(retried.key).not.toBe(conflicted.key);
});

it('keeps a replacement reference that appears during a removal conflict', async () => {
  const { server, user } = await openRemoval();
  Object.assign(server, { revision: '3', active: [replacement] });
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  const accept = await loadLatest(user);
  expect(await screen.findByText(/was removed and added again/)).toBeInTheDocument();
  expect(accept).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Remove reference' })).toBeDisabled();
  expect(removals()).toHaveLength(1);

  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  await user.click(await screen.findByRole('button', { name: 'Remove reference Replacement' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('Remove Replacement · Reference run');
  expect(server.active).toEqual([replacement]);
});

it('blocks removal of a reference that was already removed', async () => {
  const { server, user } = await openRemoval();
  Object.assign(server, { revision: '2', active: [] });
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  const accept = await loadLatest(user);
  expect(await screen.findByText('This reference was already removed.')).toBeInTheDocument();
  expect(accept).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(await screen.findByText('No active reference runs.')).toBeInTheDocument();
  expect(removals()).toHaveLength(1);
});

it('blocks removal while the references come from another revision', async () => {
  const { server, user } = await openRemoval();
  server.revision = '3';
  api.on('get', STUDY, { ...experiment, record_revision: '2' });
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  const accept = await loadLatest(user);
  expect(await screen.findByText(/changed while its references were loading/)).toBeInTheDocument();
  expect(accept).toBeDisabled();

  api.on('get', STUDY, { ...experiment, record_revision: '3' });
  await loadLatest(user);
  await waitFor(() => expect(accept).toBeEnabled());
});

it('keeps a replacement reference when the page refreshes under an open removal', async () => {
  const { server, user, view } = await openRemoval();
  Object.assign(server, { revision: '3', active: [replacement] });
  view.rerender(
    <ExperimentReferences experiment={{ ...experiment, record_revision: '3' }} active />
  );
  await user.click(screen.getByRole('button', { name: 'Remove reference' }));
  await screen.findByRole('button', { name: 'Load latest experiments' });
  expect(removals()[0].revision).toBe(studyEtag('1'));
  expect(server.active).toEqual([replacement]);
});

it('reads the references again when the experiment revision advances', async () => {
  const server = serveReferences();
  const view = await renderStudy(<ExperimentReferences experiment={experiment} active />, admin);
  await screen.findByRole('button', { name: 'Remove reference Reference' });
  Object.assign(server, { revision: '3', active: [replacement] });
  view.rerender(
    <ExperimentReferences experiment={{ ...experiment, record_revision: '3' }} active />
  );
  expect(
    await screen.findByRole('button', { name: 'Remove reference Replacement' })
  ).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Remove reference Reference' })
  ).not.toBeInTheDocument();
});

it('says why Add reference run is unavailable at the reference limit', async () => {
  api.on('get', REFERENCES, () => versioned({ references: [], total: 12, limit: 20, offset: 0 }));
  await renderStudy(<ExperimentReferences experiment={experiment} active />, admin);
  await waitFor(() =>
    expect(screen.getByRole('region', { name: 'Reference runs' })).toHaveTextContent(
      'An experiment can have at most 12 active references. Remove one to add another.'
    )
  );
  expect(screen.getByRole('button', { name: 'Add reference run' })).toBeDisabled();
});

it('requires the complete parent map and explicit reference removal for atomic moves', () => {
  const destination = { ...experiment, id: otherId };
  const draft: MoveDraft = {
    ...bindingDraft({ ...run, experiment_id: id }),
    destination: 'existing',
    unit: plannedUnit({ id: otherId }),
    experimentId: otherId,
    experimentName: 'Destination',
    acknowledgeReference: false,
  };
  const review = {
    parents: [experiment, destination],
    runs: [{ ...run, experiment_id: id }],
    units: [draft.unit!],
    references: { [otherId]: [interval] },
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

it('sends one action when the same render submits twice', async () => {
  let resolve!: (value: typeof receipt) => void;
  const write = vi.fn(
    () =>
      new Promise<typeof receipt>((done) => {
        resolve = done;
      })
  );
  const { result } = renderHook(
    () => useExperimentAction({ allowed: true, write, onDenied: vi.fn() }),
    {
      wrapper: testQueryWrapper(),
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
