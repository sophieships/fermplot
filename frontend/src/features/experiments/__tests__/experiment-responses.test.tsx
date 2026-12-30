import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import {
  analysisChoices,
  listedMetricFixture,
  responseSaveReceipt as receipt,
  selectedMetricFixture,
  yieldResponseDefinition,
} from '@/__tests__/fixtures/response';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type {
  ScalarResponseDefinition as ResponseDefinition,
  ResponsePage,
} from '@/lib/api/endpoints/experiment-responses';
import { ExperimentResponses } from '../components/experiment-responses';
import {
  command,
  connectionLost,
  renderStudy,
  serveCapabilities,
  studyEtag,
  versioned,
} from './api-fixtures';
import { ids, spec as peakSpec } from './study-results-fixtures';

const RESPONSES = '/api/experiments/{experiment_id}/responses';
const { experiment: id, metric, unit } = ids;
const definition: ResponseDefinition = {
  id: ids.response,
  label: 'Peak titer',
  position: 1,
  objective: 'target',
  target_value: '2.50',
  range_low: null,
  range_high: null,
  is_primary: true,
  analysis_scale: 'raw',
  quantity: null,
  retired_at: null,
  active_spec: {
    id: ids.specVersion,
    version: 2,
    spec: peakSpec,
    choices: [],
    spec_digest: 'a'.repeat(64),
    method: 'max:v1',
    metric_id: metric,
    output_unit_id: unit,
    output_dimensionless: false,
    created_at: '2026-09-05T00:00:00Z',
  },
};
const experiment = experimentFixture({ id, planned_unit_count: 1 });
let api: ApiFetchStub;

function serveResponses(responses: ResponsePage['responses'], revision = '1') {
  api.on('get', RESPONSES, () =>
    versioned({ responses, total: responses.length, limit: 20, offset: 0 }, revision)
  );
}

/** Every batch the page sent, as the server would deduplicate it. */
const saves = () => api.requestsTo('put', RESPONSES).map(command);

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  serveResponses([definition]);
  const titer = selectedMetricFixture({
    id: metric,
    default_unit_id: unit,
    updated_at: experiment.updated_at,
  });
  api.on('get', '/api/experiments/{experiment_id}', experiment);
  api.on('get', '/api/units', [
    unitFixture({
      id: unit,
      name: 'gram per litre',
      symbol: 'g/L',
      unit_type: 'concentration',
      base_unit_id: null,
    }),
  ]);
  api.on('get', '/api/metrics', () => ({
    metrics: [listedMetricFixture(titer)],
    total: 1,
    limit: 50,
    offset: 0,
  }));
  api.on('get', '/api/metric-types/selected', { catalogue_epoch: '1', metrics: [titer] });
  api.on('get', '/api/analysis-choices', () => analysisChoices);
  api.on('get', '/api/event-kinds', []);
  api.on('get', '/api/balance-methods', () => ({ entry_roles: [], methods: [] }));
  api.on('put', RESPONSES, receipt);
});

function render(study = experiment) {
  return renderStudy(<ExperimentResponses experiment={study} active />);
}

async function editPeakTiter(study = experiment) {
  const user = userEvent.setup();
  await render(study);
  await user.click(await screen.findByRole('button', { name: 'Edit response Peak titer' }));
  return user;
}

it('shows an unknown definition window and objective without enabling edits', async () => {
  const response: ResponseDefinition = {
    ...definition,
    objective: 'rank' as ResponseDefinition['objective'],
    active_spec: {
      ...definition.active_spec,
      spec: {
        ...definition.active_spec.spec,
        selection: {
          ...definition.active_spec.spec.selection,
          window: {
            kind: 'cycle',
          } as unknown as ResponseDefinition['active_spec']['spec']['selection']['window'],
        },
      },
    },
  };
  serveResponses([response]);
  await render();
  expect(await screen.findByText('Unknown objective')).toBeVisible();
  expect(screen.getByText(/unknown window/)).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Edit response Peak titer' })).toBeDisabled();
});

describe('Responses section', () => {
  it('lists each definition with its objective, calculation and immutable spec version', async () => {
    await render();
    const row = await screen.findByRole('row', { name: /Peak titer/ });
    expect(row).toHaveTextContent('Target value 2.50');
    expect(row).toHaveTextContent('Maximum of Titer, every observation, in g/L');
    expect(row).toHaveTextContent('Version 2');
    expect(row).toHaveTextContent('Primary');
    expect(screen.queryByText('1 / 12 active')).not.toBeInTheDocument();
  });

  it('lists a balance and still opens the scalar editor', async () => {
    serveResponses([
      definition,
      { ...yieldResponseDefinition(metric, unit), position: 2, is_primary: false },
    ]);
    await render();
    const row = await screen.findByRole('row', { name: /Yield/ });
    expect(row).toHaveTextContent('in g/g');
    expect(row).toHaveTextContent('Active');
    await userEvent.click(within(row).getByText('Definition details'));
    expect(within(row).getByText('Formed concentration · Titer')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Edit response Yield' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Edit all active' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Add response' }));
    const [existing, added] = screen.getAllByLabelText('Label');
    expect(existing).toHaveValue('Peak titer');
    expect(existing).toBeEnabled();
    expect(added).toHaveValue('');
  });

  it('sends only a changed label when the original has padded spec and decimal strings', async () => {
    const original = definition.active_spec.spec;
    const spec: typeof original = {
      ...original,
      input: { ...original.input, source_kind: 'assay_results', assay_method: '  HPLC  ' },
    };
    serveResponses([
      {
        ...definition,
        target_value: ' 2.50 ',
        active_spec: { ...definition.active_spec, spec },
      },
    ]);
    const user = await editPeakTiter();
    await user.clear(screen.getByLabelText('Label'));
    await user.type(screen.getByLabelText('Label'), 'Peak titer revised');
    expect(screen.queryByText(/prediction checks/)).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(saves()[0].body).toEqual({
      responses: [{ id: 'eeeeeeee-1111-4222-8333-444444444444', label: 'Peak titer revised' }],
      change_reason: 'correction',
    });
  });

  it('names unknown phase and event selectors and definition detail values', async () => {
    type Spec = ResponseDefinition['active_spec']['spec'];
    const original = definition.active_spec.spec;
    const rows: ResponseDefinition[] = [
      {
        ...definition,
        label: 'Unknown method response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            input: {
              ...original.input,
              source_kind: 'constructor' as Spec['input']['source_kind'],
              assay_method: 'Future instrument',
            },
            calculation: {
              ...original.calculation,
              method: 'constructor',
            } as unknown as Spec['calculation'],
            selection: {
              ...original.selection,
              window: {
                kind: 'phase',
                phase: {
                  policy: 'by_cycle',
                },
              } as unknown as Spec['selection']['window'],
            },
          },
        },
      },
      {
        ...definition,
        id: 'eeeeeeee-1111-4222-8333-444444444445',
        label: 'Event response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            calculation: {
              method: 'event_value:v1',
              parameters: { selection: 'constructor', tolerance_hours: 1 },
            } as unknown as Spec['calculation'],
            selection: {
              ...original.selection,
              window: {
                kind: 'event',
                event: {
                  policy: 'by_cycle',
                },
              } as unknown as Spec['selection']['window'],
            },
          },
        },
      },
      {
        ...definition,
        id: 'eeeeeeee-1111-4222-8333-444444444446',
        label: 'Rate response',
        active_spec: {
          ...definition.active_spec,
          spec: {
            ...original,
            calculation: {
              method: 'rate:v1',
              parameters: {
                fit: 'robust',
                input_basis: { unit_id: unit, dimensionless: false },
              },
            } as unknown as Spec['calculation'],
          },
        },
      },
    ];
    serveResponses(rows);
    const user = userEvent.setup();
    await render();
    const phase = within(await screen.findByRole('row', { name: /Unknown method response/ }));
    const event = within(screen.getByRole('row', { name: /Event response/ }));
    const rate = within(screen.getByRole('row', { name: /Rate response/ }));
    expect(phase.getByText(/unknown phase selector/)).toBeVisible();
    expect(event.getByText(/unknown event selector/)).toBeVisible();
    await user.click(phase.getByText('Definition details'));
    expect(await phase.findByText('Unknown method')).toBeVisible();
    expect(phase.getByText('Unknown source')).toBeVisible();
    expect(phase.queryByText('Assay method')).toBeNull();
    await user.click(event.getByText('Definition details'));
    expect(await event.findByText('Unknown event selection')).toBeVisible();
    await user.click(rate.getByText('Definition details'));
    expect(await rate.findByText('Unknown fit')).toBeVisible();
    await user.click(rate.getByRole('button', { name: 'Edit response Rate response' }));
    expect(screen.getByLabelText('Rate fit')).toHaveValue('robust');
  });

  it('saves a context-only edit without resending the spec', async () => {
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'descriptive');
    expect(screen.queryByText(/prediction checks/)).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(saves()).toEqual([
      {
        path: `/api/experiments/${id}/responses`,
        body: {
          responses: [{ id: definition.id, objective: 'descriptive', target_value: null }],
          change_reason: 'protocol_update',
        },
        key: expect.stringMatching(/^ui-/),
        revision: studyEtag('1'),
      },
    ]);
  });

  it.each([
    { revision: '1', warn: false },
    { revision: '2', warn: true },
  ])('checks a zero unit count against response revision $revision', async ({ revision, warn }) => {
    serveResponses([definition], revision);
    const user = await editPeakTiter(experimentFixture({ id, planned_unit_count: 0 }));
    await user.click(screen.getByLabelText('Retire this response'));
    expect(Boolean(screen.queryByText(/prediction checks/))).toBe(warn);
  });

  it('warns before retirement and clears the warning on undo', async () => {
    const user = await editPeakTiter();
    const retire = screen.getByLabelText('Retire this response');
    await user.click(retire);
    expect(
      screen.getByText(/closes any prediction checks awaiting a run for Peak titer/)
    ).toBeVisible();
    await user.click(retire);
    expect(screen.queryByText(/prediction checks/)).toBeNull();
  });

  it('sends the full effective spec when the calculation changes', async () => {
    const user = await editPeakTiter();
    await user.click(screen.getByLabelText('Include suspect observations'));
    expect(screen.getByText(/prediction checks/)).toHaveTextContent(
      /comparisons become unavailable/
    );
    await user.click(screen.getByRole('radio', { name: 'Data curation' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    const [{ body }] = saves();
    expect(body).toEqual({
      responses: [
        {
          id: definition.id,
          spec: {
            ...definition.active_spec.spec,
            selection: { ...definition.active_spec.spec.selection, quality: ['good', 'suspect'] },
          },
        },
      ],
      change_reason: 'data_curation',
    });
  });

  it('retains a conflicted draft until the latest revision is reviewed, then sends a fresh key', async () => {
    api.on('put', RESPONSES, inTurn(refusal(412, 'Precondition failed'), receipt));
    const user = await editPeakTiter();
    await user.clear(screen.getByLabelText('Label'));
    await user.type(screen.getByLabelText('Label'), 'Peak titer (72 h)');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText(/This experiment changed/);
    expect(screen.getByLabelText('Label')).toHaveValue('Peak titer (72 h)');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    api.on('get', '/api/experiments/{experiment_id}', { ...experiment, record_revision: '2' });
    serveResponses([definition], '2');
    await user.click(screen.getByRole('button', { name: 'Load latest responses' }));
    await user.click(
      await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
    );
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(saves()).toHaveLength(2));
    const [first, retry] = saves();
    expect(retry.revision).toBe(studyEtag('2'));
    expect(retry.key).not.toBe(first.key);
    expect(retry.body).toEqual(first.body);
  });

  it('replays an uncertain batch with the same body, key and revision', async () => {
    api.on('put', RESPONSES, inTurn(connectionLost, receipt));
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
    await user.click(screen.getByRole('button', { name: 'Recover saved response batch' }));
    await user.click(screen.getByRole('button', { name: 'Retry saved batch' }));
    await screen.findByText('Response changes saved.');
    const [first, retry] = saves();
    expect(retry).toEqual(first);
  });

  it('declares the analysis scale of a new response and locks it on an existing one', async () => {
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Add response' }));
    const [existing, added] = screen.getAllByLabelText('Analysis scale');
    expect(existing).toBeDisabled();
    expect(existing).toHaveValue('raw');
    expect(added).toHaveValue('raw');
    expect(added).toHaveDisplayValue('Raw scale · arithmetic mean');
    expect(added).toHaveAccessibleDescription(/equal variance on this scale/);
    await user.selectOptions(added, 'log');
    expect(added).toHaveDisplayValue('Log scale · geometric mean');
    await user.type(screen.getAllByLabelText('Label')[1], 'Peak acetate');
    await user.click(screen.getAllByLabelText('Metric')[1]);
    await user.click(await screen.findByRole('option', { name: /Titer/ }));
    await user.selectOptions(screen.getAllByLabelText('Output unit')[1], unit);
    expect(screen.queryByText(/prediction checks/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    const [{ body }] = saves();
    expect(body).toMatchObject({
      responses: [{ label: 'Peak acetate', analysis_scale: 'log' }],
    });
  });

  it('lets a viewer inspect definitions without any authoring control', async () => {
    const user = userEvent.setup();
    serveCapabilities(api, (operation) => operation !== 'responses.write');
    await render();
    await screen.findByRole('row', { name: /Peak titer/ });
    expect(
      screen.getByText('Planning changes are unavailable in this workspace.')
    ).toBeInTheDocument();
    await user.click(screen.getByText('Definition details'));
    await screen.findByText('Time-series measurements');
    expect(screen.getByText('good')).toBeInTheDocument();
    expect(screen.getByText(definition.active_spec.id)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Edit/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add response' })).toBeNull();
  });

  it('drops a private draft when the study is no longer visible', async () => {
    api.on('put', RESPONSES, refusal(404, 'Not found'));
    const user = await editPeakTiter();
    await user.selectOptions(screen.getByLabelText('Objective'), 'minimize');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(screen.queryByLabelText('Objective')).toBeNull());
    expect(screen.queryByRole('button', { name: 'Recover saved response batch' })).toBeNull();
  });

  it('requires a change reason (and note for Other) when editing or retiring an existing response', async () => {
    const user = await editPeakTiter();
    await user.click(screen.getByLabelText('Retire this response'));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Select a change reason.')).toBeVisible();
    expect(saves()).toHaveLength(0);

    await user.click(screen.getByRole('radio', { name: 'Other' }));
    const note = screen.getByLabelText('Note (required)');
    expect(note).toBeRequired();
    await user.type(note, '   ');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Enter a note when selecting Other.')).toBeVisible();
    expect(saves()).toHaveLength(0);

    await user.clear(note);
    await user.type(note, 'Replaced by HPLC assay');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Response changes saved.');
    expect(saves()[0].body).toEqual({
      responses: [{ id: definition.id, retire: true }],
      change_reason: 'other',
      change_reason_note: 'Replaced by HPLC assay',
    });
  });
});

describe('response revision coherence', () => {
  const finalTiter: ResponseDefinition = {
    ...definition,
    id: 'eeeeeeee-1111-4222-8333-444444444445',
    label: 'Final titer',
    position: 2,
    is_primary: false,
    active_spec: { ...definition.active_spec, id: 'dddddddd-1111-4222-8333-444444444445' },
  };
  const minimumSpec = {
    ...peakSpec,
    calculation: { method: 'min:v1' as const, parameters: {} },
  };
  const minimum: ResponseDefinition = {
    ...definition,
    active_spec: {
      ...definition.active_spec,
      id: 'dddddddd-1111-4222-8333-444444444446',
      version: 3,
      method: 'min:v1',
      spec: minimumSpec,
    },
  };
  const retired = { ...definition, retired_at: experiment.created_at };
  const editAll = { name: 'Edit all active' };
  const save = { name: 'Save changes' };
  const accept = { name: 'Use reviewed revision for my changes' };
  const showRetired = { name: 'Include retired responses' };

  function serveRevision(revision: string, rows: ResponseDefinition[]) {
    api.on('get', '/api/experiments/{experiment_id}', { ...experiment, record_revision: revision });
    api.on('get', RESPONSES, ({ query }) => {
      const responses = rows.filter(
        (row) => query.get('include_retired') === 'true' || !row.retired_at
      );
      return versioned({ responses, total: responses.length, limit: 20, offset: 0 }, revision);
    });
  }

  async function includeSuspect(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getAllByLabelText('Include suspect observations')[0]);
    await user.click(screen.getByRole('radio', { name: 'Data curation' }));
    await user.click(screen.getByRole('button', save));
  }

  async function startEditing(user: ReturnType<typeof userEvent.setup>) {
    await waitFor(() => expect(screen.getByRole('button', editAll)).toBeEnabled());
    await user.click(screen.getByRole('button', editAll));
  }

  const suspectSpec = (spec: ResponseDefinition['active_spec']['spec']) => ({
    ...spec,
    selection: { ...spec.selection, quality: ['good', 'suspect'] },
  });

  it('refuses edits across two revisions until both reads are refreshed', async () => {
    const user = userEvent.setup();
    serveRevision('1', [definition, finalTiter]);
    await render();
    serveRevision('2', [minimum, finalTiter]);
    await user.click(screen.getByRole('checkbox', showRetired));

    expect(await screen.findByText('The experiment changed across these responses.')).toBeVisible();
    expect(screen.getByRole('row', { name: /Peak titer/ })).toHaveTextContent('Minimum of Titer');
    expect(screen.getByRole('button', editAll)).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add response' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Edit response Peak titer' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Refresh responses' }));
    await startEditing(user);
    await includeSuspect(user);
    await screen.findByText('Response changes saved.');
    expect(saves()).toEqual([
      expect.objectContaining({
        revision: studyEtag('2'),
        body: {
          responses: [{ id: definition.id, spec: suspectSpec(minimumSpec) }],
          change_reason: 'data_curation',
        },
      }),
    ]);
  });

  it('saves a bulk edit when both reads share one revision', async () => {
    const user = userEvent.setup();
    serveRevision('1', [definition, finalTiter]);
    await render();
    await user.click(screen.getByRole('checkbox', showRetired));
    await startEditing(user);
    expect(screen.queryByText('The experiment changed across these responses.')).toBeNull();
    await user.type(screen.getAllByLabelText('Label')[1], ' (72 h)');
    await includeSuspect(user);
    await screen.findByText('Response changes saved.');
    expect(saves()).toEqual([
      expect.objectContaining({
        revision: studyEtag('1'),
        body: {
          responses: [
            { id: definition.id, spec: suspectSpec(peakSpec) },
            { id: finalTiter.id, label: 'Final titer (72 h)' },
          ],
          change_reason: 'data_curation',
        },
      }),
    ]);
  });

  async function reviewConflict(current: ResponseDefinition[], includeRetired = false) {
    const user = userEvent.setup();
    serveRevision('1', [definition, finalTiter]);
    api.on('put', RESPONSES, inTurn(refusal(412, 'Precondition failed'), receipt));
    await render();
    if (includeRetired) await user.click(screen.getByRole('checkbox', showRetired));
    await startEditing(user);
    await includeSuspect(user);
    await screen.findByText(/This experiment changed/);
    serveRevision('2', current);
    await user.click(screen.getByRole('button', { name: 'Load latest responses' }));
    await screen.findByRole('heading', { name: 'Latest saved responses' });
    return user;
  }

  it.each([
    {
      change: 'changed method',
      current: [minimum, finalTiter],
      reason: 'The definition of Peak titer changed.',
    },
    {
      change: 'changed objective of a response the draft left alone',
      current: [
        definition,
        { ...finalTiter, objective: 'descriptive' as const, target_value: null },
      ],
      reason: 'The definition of Final titer changed.',
    },
    {
      change: 'retired response',
      current: [retired, finalTiter],
      reason: 'Peak titer was retired.',
    },
    {
      change: 'retired response that stays listed',
      current: [retired, finalTiter],
      includeRetired: true,
      reason: 'Peak titer was retired.',
    },
  ])('refuses to reapply a draft after a $change', async ({ current, includeRetired, reason }) => {
    const user = await reviewConflict(current, includeRetired);
    expect(screen.getByText(reason)).toBeVisible();
    expect(screen.getByRole('button', accept)).toBeDisabled();
    await user.click(screen.getByRole('button', accept));
    await user.click(screen.getByRole('button', save));
    expect(saves()).toHaveLength(1);
  });

  it('starts again from the current responses after a refused draft is cancelled', async () => {
    const user = await reviewConflict([minimum, finalTiter]);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await screen.findByText(/Minimum of Titer/);
    await startEditing(user);
    await includeSuspect(user);
    await screen.findByText('Response changes saved.');
    expect(saves()[1]).toMatchObject({
      revision: studyEtag('2'),
      body: { responses: [{ id: definition.id, spec: suspectSpec(minimumSpec) }] },
    });
  });

  it('reapplies a bulk draft when only another response was added', async () => {
    const added = {
      ...finalTiter,
      id: 'eeeeeeee-1111-4222-8333-444444444446',
      label: 'Late titer',
    };
    const user = await reviewConflict([definition, finalTiter, { ...added, position: 3 }]);
    await user.click(screen.getByRole('button', accept));
    await user.click(screen.getByRole('button', save));
    await screen.findByText('Response changes saved.');
    const [first, retry] = saves();
    expect(retry.revision).toBe(studyEtag('2'));
    expect(retry.body).toEqual(first.body);
  });
});
