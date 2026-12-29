import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, refusal } from '@/__tests__/fetch-stub';
import { ids } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardIds,
  boardReceipt,
  completeBinding,
  pickMetric,
  runComparisonTemplate,
  studyResponseTemplate,
  templatePreview,
} from '@/__tests__/fixtures/board-test-fixtures';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import {
  METRIC_ID,
  pending,
  sent,
  stubPickers,
} from '@/features/artifacts/__tests__/artifact-api-stub';
import TemplatesView from '../templates-view';
import { catalogue, stubBoardApi, TEMPLATES } from './board-api-stub';

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));

const PREVIEW = '/api/templates/{key}/preview';
const INSTANTIATE = '/api/templates/{key}/instantiate';
const RUN_A = '64810e7e-e135-4bac-88bb-76d9e68a1663';
const RUN_B = '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699';

let api: ReturnType<typeof stubBoardApi>;
const previews = () => api.requestsTo('post', PREVIEW);
const creations = () => api.requestsTo('post', INSTANTIATE).map(sent);
const runs = [
  runListItemFixture({ id: RUN_A, name: 'Fed-batch 12' }),
  runListItemFixture({ id: RUN_B, name: 'Fed-batch 13' }),
];

beforeEach(() => {
  api = stubBoardApi();
  stubPickers(api, { runs });
  api.on('post', PREVIEW, templatePreview());
  api.on(
    'post',
    INSTANTIATE,
    boardReceipt({ operation: 'templates.instantiate', status_code: 201 })
  );
});

const openLibrary = (role: TestUser['role'] = 'technician') =>
  renderApp(<TemplatesView />, { auth: { role }, url: '/templates' });

async function bind(role?: TestUser['role']) {
  const { router } = await openLibrary(role);
  await userEvent.click(await screen.findByRole('button', { name: 'Bind this template' }));
  return router;
}

const requestPreview = () => userEvent.click(screen.getByRole('button', { name: 'Preview' }));

async function previewCompleteBinding() {
  await bind();
  await completeBinding();
  await requestPreview();
}

describe('starter template catalogue', () => {
  it('holds a skeleton while the catalogue is in flight', async () => {
    api.on('get', TEMPLATES, pending());
    const { container } = await openLibrary();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  });

  it('offers a retry when the catalogue cannot be loaded', async () => {
    api.on('get', TEMPLATES, new Response(null, { status: 500 }));
    await openLibrary();
    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();

    const reads = api.requestsTo('get', TEMPLATES).length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.requestsTo('get', TEMPLATES).length).toBeGreaterThan(reads));
  });

  it('says so when this build ships no template', async () => {
    api.on('get', TEMPLATES, catalogue());
    await openLibrary();
    expect(await screen.findByText('This build ships no starter template.')).toBeInTheDocument();
  });

  it('names every typed slot, its bounds and the items the template generates', async () => {
    await openLibrary();
    const slots = await screen.findByRole('region', {
      name: 'Slots of Run comparison with interpretation',
    });
    expect(within(slots).getByText(/Required\. 2–12 entries\./)).toBeInTheDocument();

    const items = screen.getByRole('region', {
      name: 'Items of Run comparison with interpretation',
    });
    expect(within(items).getByText(/1\. Run comparison/)).toBeInTheDocument();
    expect(within(items).getByText(/cites Run comparison/)).toBeInTheDocument();
    expect(screen.queryByText(/run-comparison:v2/)).not.toBeInTheDocument();
  });

  it('names the items a narrative cites by their titles', async () => {
    api.on('get', TEMPLATES, catalogue(studyResponseTemplate()));
    await openLibrary();
    const items = await screen.findByRole('region', {
      name: 'Items of Study response table with indicator',
    });
    expect(
      within(items).getByText(', cites Response table and Mean of the selected response')
    ).toBeInTheDocument();
  });

  it('shows an unsupported slot without rendering an input for it', async () => {
    const template = runComparisonTemplate();
    Reflect.set(template.slots[0], 'slot_type', '__proto__');
    Reflect.set(template.items[0], 'kind', '__proto__');
    api.on('get', TEMPLATES, catalogue(template));

    await bind();

    expect(screen.getAllByText('Unsupported binding slot')).toHaveLength(2);
    expect(screen.getByText(/Unknown artifact kind/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Fed-batch 12' })).toBeNull();
  });
});

describe('binding, preview and instantiation', () => {
  it('opens and closes the binder from one button that reports its state', async () => {
    await openLibrary();
    const toggle = await screen.findByRole('button', { name: 'Bind this template' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'Preview' })).toBeInTheDocument();

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('lets a viewer preview a template but not create the board', async () => {
    await bind('viewer');

    expect(screen.getByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Create the board' })).not.toBeInTheDocument();
  });

  it('lets a technician create the board from a template', async () => {
    await bind();

    expect(screen.getByRole('button', { name: 'Create the board' })).toBeEnabled();
  });

  it('refuses an incomplete binding without sending a request', async () => {
    await bind();
    await requestPreview();

    expect(screen.getByText('Runs: this template needs a selection.')).toBeInTheDocument();
    expect(screen.getByText('Metric: this template needs a value.')).toBeInTheDocument();
    expect(screen.getByText('Nothing was prepared and no board was created.')).toBeInTheDocument();
    expect(previews()).toEqual([]);
  });

  it('refuses a selection outside the size the template declares', async () => {
    await bind();
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Fed-batch 12' }));
    await pickMetric();
    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Aeration study');
    await userEvent.type(screen.getByRole('textbox', { name: /^Narrative/ }), 'Text.');
    await requestPreview();

    expect(screen.getByText('Runs: at least 2 are needed; 1 given.')).toBeInTheDocument();
    expect(previews()).toEqual([]);
  });

  it('previews the repaired binding and draws every prepared item', async () => {
    await previewCompleteBinding();

    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();
    const [request] = previews();
    expect(request.pathParams).toEqual({ key: 'run-comparison:v2' });
    expect(request.body).toEqual({
      bindings: {
        run_ids: [RUN_A, RUN_B],
        acquisition_ids: null,
        metric_id: METRIC_ID,
        experiment_id: null,
        response_id: null,
        title: 'Aeration study',
        narrative: 'The treated runs ran higher.',
      },
    });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getByText(/Nothing is saved yet/)).toBeInTheDocument();
  });

  it('says a previewed narrative has no evidence until the template is instantiated', async () => {
    await previewCompleteBinding();

    const item = await screen.findByRole('region', {
      name: 'Prepared item: Aeration study: interpretation',
    });
    expect(
      within(item).getByText(/its citations resolve only once the template is instantiated/)
    ).toBeInTheDocument();
    expect(within(item).getByText(/It will cite Run comparison\./)).toBeInTheDocument();
  });

  it('picks a response from the chosen experiment and clears it when the experiment changes', async () => {
    api.on('get', TEMPLATES, catalogue(studyResponseTemplate()));
    stubPickers(api, {
      runs,
      experiments: [
        experimentFixture({ id: ids.experiment, name: 'Titer study' }),
        experimentFixture({ id: '30000000-0000-4000-8000-000000000002', name: 'Feed study' }),
      ],
    });
    await bind();
    const experiment = screen.getByRole('combobox', { name: /^Experiment/ });
    const response = screen.getByRole('combobox', { name: /^Response/ });

    await chooseOption(experiment, 'Titer study', userEvent);
    await chooseOption(response, 'Final titer', userEvent);
    expect(response).toHaveTextContent('Final titer');

    await chooseOption(experiment, 'Feed study', userEvent);
    expect(response).toHaveTextContent('Select response');

    await chooseOption(experiment, 'Titer study', userEvent);
    await chooseOption(response, 'Final titer', userEvent);
    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Titer review');
    await userEvent.type(screen.getByRole('textbox', { name: /^Narrative/ }), 'Titer held.');
    await requestPreview();

    await waitFor(() => expect(previews()).toHaveLength(1));
    const [request] = previews();
    expect(request.pathParams).toEqual({ key: 'study-response-review:v4' });
    expect(request.body).toEqual({
      bindings: {
        run_ids: null,
        acquisition_ids: null,
        metric_id: null,
        experiment_id: ids.experiment,
        response_id: ids.response,
        title: 'Titer review',
        narrative: 'Titer held.',
      },
    });
  });

  it('names the aggregate budget that refused the whole template', async () => {
    api.on(
      'post',
      PREVIEW,
      refusal(422, {
        code: 'template_budget_exceeded',
        limit: 'retained_points',
        requested: 240000,
        allowed: 120000,
      })
    );
    await previewCompleteBinding();

    expect(
      await screen.findByText(
        'The whole template was refused by the aggregate retained points budget: 240000 requested against an allowance of 120000. Nothing was prepared and nothing was saved.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('names the bounded read that refused one item, in the words the artifact routes use', async () => {
    api.on(
      'post',
      PREVIEW,
      refusal(422, {
        code: 'scientific_query_refused',
        refusals: [{ limit: 'series_runs', requested: 40, allowed: 12 }],
      })
    );
    await previewCompleteBinding();

    expect(
      await screen.findByText(
        'This selection exceeds what one read may cover (runs in a series selection: 40 requested, 12 allowed). Narrow it and try again.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('says the whole template ran out of interactive time and prepared nothing', async () => {
    api.on('post', PREVIEW, refusal(503, { code: 'template_deadline_exceeded' }));
    await previewCompleteBinding();

    expect(
      await screen.findByText(
        'The whole template spent the time one interactive read is allowed. Nothing was prepared and nothing was saved.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('shows no partial preview when a bound identity is not visible', async () => {
    api.on('post', PREVIEW, refusal(404, { code: 'not_found' }));
    await previewCompleteBinding();

    expect(
      await screen.findByText(
        'One bound run, experiment, metric or response is not visible in this workspace. Nothing was prepared and no board was created.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('instantiates under one idempotency key and opens the board it made', async () => {
    const router = await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

    await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
    expect(router.history.length).toBe(2);
    expect(creations()).toMatchObject([{ key: expect.stringMatching(/^ui-/) }]);
  });

  it('repairs a refused binding, previews it, then instantiates the board it drew', async () => {
    const router = await bind();

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Fed-batch 12' }));
    await requestPreview();
    expect(screen.getByText('Runs: at least 2 are needed; 1 given.')).toBeInTheDocument();
    expect(previews()).toEqual([]);

    await userEvent.click(screen.getByRole('checkbox', { name: 'Fed-batch 13' }));
    await pickMetric();
    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Aeration study');
    await userEvent.type(
      screen.getByRole('textbox', { name: /^Narrative/ }),
      'The treated runs ran higher.'
    );
    await requestPreview();

    const drawn = await screen.findByRole('region', {
      name: 'Prepared item: Aeration study: comparison',
    });
    expect(within(drawn).getByRole('table')).toBeInTheDocument();
    expect(screen.queryByText(/at least 2 are needed/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
    expect(creations()).toHaveLength(1);
  });

  it('reports an undeclared slot the server refused and creates no board', async () => {
    api.on(
      'post',
      INSTANTIATE,
      refusal(422, { code: 'template_slot_unknown', slots: ['response_id'] })
    );
    const router = await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

    expect(
      await screen.findByText('This template does not declare response_id. Nothing was prepared.')
    ).toBeInTheDocument();
    expect(router.state.location.href).toBe('/templates');
  });
});

describe('a template preview follows the binding it was prepared from', () => {
  it('hides a preview once a slot is edited after it', async () => {
    await previewCompleteBinding();
    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();

    await userEvent.type(screen.getByRole('textbox', { name: /^Narrative/ }), ' Again.');

    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('drops a preview that answers after a slot was edited', async () => {
    const answer = deferredReply<ReturnType<typeof templatePreview>>();
    api.on('post', PREVIEW, answer.promise);
    await previewCompleteBinding();
    expect(screen.getByRole('button', { name: 'Preparing preview…' })).toBeDisabled();

    await userEvent.click(screen.getByRole('checkbox', { name: 'Fed-batch 13' }));
    answer.resolve(templatePreview());

    expect(await screen.findByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('instantiates the binding the form holds, not the one previewed before an edit', async () => {
    await previewCompleteBinding();
    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();

    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), ' 2');
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

    await waitFor(() => expect(creations()).toHaveLength(1));
    expect(previews()[0].body).toMatchObject({ bindings: { title: 'Aeration study' } });
    expect(creations()[0].body).toMatchObject({ bindings: { title: 'Aeration study 2' } });
  });
});

it('keeps template creation closed for an unfamiliar committed result kind', async () => {
  const receipt = boardReceipt();
  Reflect.set(receipt.result, 'kind', 'scheduled_board');
  api.on('post', INSTANTIATE, receipt);
  const router = await bind();
  await completeBinding();
  await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

  expect(
    await screen.findByText('Board created. The board link is unavailable.')
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Create the board' })).toBeNull();
  expect(creations()).toHaveLength(1);
  expect(router.state.location.href).toBe('/templates');
});
