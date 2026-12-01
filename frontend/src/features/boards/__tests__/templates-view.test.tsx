import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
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
import { responseDefinition, selectedMetricFixture } from '@/__tests__/fixtures/response';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { templatesAPI } from '@/lib/api/endpoints/boards';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import TemplatesView from '../templates-view';

vi.mock(
  '@/lib/api/endpoints/boards',
  () =>
    ({
      boardsAPI: {
        list: vi.fn(),
        get: vi.fn(),
        create: vi.fn(),
        update: vi.fn(),
        archive: vi.fn(),
      },
      templatesAPI: { list: vi.fn(), preview: vi.fn(), instantiate: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/boards')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), acquisitions: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: { metrics: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
    isSwitching: false,
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));

const list = vi.mocked(templatesAPI.list);
const preview = vi.mocked(templatesAPI.preview);

const RUN_A = '64810e7e-e135-4bac-88bb-76d9e68a1663';
const RUN_B = '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699';
const METRIC = '0e7c0c0b-d266-4b06-829d-9607ec6c5481';
const EXPERIMENT = '3b0f6a52-5c1e-4c55-9a43-8e2f3d0b7a11';
const RESPONSE = '5d7c1e2a-9f4b-4a63-8c1d-2e6f7a8b9c01';

beforeEach(() => {
  vi.clearAllMocks();
  session.role = 'technician';
  list.mockResolvedValue({ schema_version: 1, templates: [runComparisonTemplate()] });
  vi.mocked(runsAPI.list).mockResolvedValue({
    limit: 50,
    offset: 0,
    runs: [
      runListItemFixture({ id: RUN_A, name: 'Fed-batch 12' }),
      runListItemFixture({ id: RUN_B, name: 'Fed-batch 13' }),
    ],
    total: 2,
  });
  vi.mocked(runsAPI.acquisitions).mockResolvedValue(
    runAcquisitionPageFixture({ acquisitions: [] })
  );
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [selectedMetricFixture({ id: METRIC })],
    catalogue_epoch: '1',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [metricFixture('titer', 'Titer', { id: METRIC })],
    total: 1,
  });
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [experimentFixture({ id: EXPERIMENT, name: 'Titer study' })],
    total: 1,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: {
      responses: [responseDefinition({ id: RESPONSE, label: 'Final titer' })],
      total: 1,
      limit: 20,
      offset: 0,
    },
    etag: '"experiment:1:1"',
  });
});

async function bind() {
  const { router } = await renderWithProviders(<TemplatesView />, { url: '/templates' });
  await userEvent.click(await screen.findByRole('button', { name: 'Bind this template' }));
  return router;
}

describe('starter template library', () => {
  it('shows an unsupported slot without rendering an input for it', async () => {
    const template = runComparisonTemplate();
    Reflect.set(template.slots[0], 'slot_type', '__proto__');
    Reflect.set(template, 'mode', 'constructor');
    Reflect.set(template.items[0], 'kind', '__proto__');
    list.mockResolvedValue({ schema_version: 1, templates: [template] });

    await bind();

    expect(screen.getAllByText('Unsupported binding slot')).toHaveLength(2);
    expect(screen.getByText('Unknown mode')).toBeInTheDocument();
    expect(screen.getByText(/Unknown artifact kind/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Fed-batch 12' })).toBeNull();
  });

  it('holds a skeleton while the catalogue is in flight', async () => {
    list.mockReturnValue(new Promise(() => undefined));
    const { container } = await renderWithProviders(<TemplatesView />);
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  });

  it('offers a retry when the catalogue cannot be loaded', async () => {
    list.mockRejectedValue(new APIError(500, 'Server error'));
    await renderWithProviders(<TemplatesView />);
    expect(await screen.findByText(/Could not load the starter templates/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('says so when this build ships no template', async () => {
    list.mockResolvedValue({ schema_version: 1, templates: [] });
    await renderWithProviders(<TemplatesView />);
    expect(await screen.findByText('This build ships no starter template.')).toBeInTheDocument();
  });

  it('names every typed slot, its bounds and the items the template generates', async () => {
    await renderWithProviders(<TemplatesView />);
    const slots = await screen.findByRole('region', {
      name: 'Slots of Run comparison with interpretation',
    });
    expect(within(slots).getByText(/Required\. 2–12 entries\./)).toBeInTheDocument();

    const items = screen.getByRole('region', {
      name: 'Items of Run comparison with interpretation',
    });
    expect(within(items).getByText(/1\. Run comparison/)).toBeInTheDocument();
    expect(within(items).getByText(/cites Run comparison/)).toBeInTheDocument();
    expect(screen.queryByText(/run-comparison:v1/)).not.toBeInTheDocument();
  });

  it('names the items a narrative cites by their titles', async () => {
    list.mockResolvedValue({ schema_version: 1, templates: [studyResponseTemplate()] });
    await renderWithProviders(<TemplatesView />);
    const items = await screen.findByRole('region', {
      name: 'Items of Study response table with indicators',
    });
    expect(
      within(items).getByText(', cites Response table and Mean of the selected response')
    ).toBeInTheDocument();
  });
});

describe('binding, preview and instantiation', () => {
  it('opens and closes the binder from one button that reports its state', async () => {
    await renderWithProviders(<TemplatesView />);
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
    session.role = 'viewer';
    await bind();

    expect(screen.getByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Create the board' })).not.toBeInTheDocument();
  });

  it('lets a technician create the board from a template', async () => {
    await bind();

    expect(screen.getByRole('button', { name: 'Create the board' })).toBeEnabled();
  });

  it('refuses an incomplete binding without sending a request', async () => {
    await bind();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(screen.getByText('Runs: this template needs a selection.')).toBeInTheDocument();
    expect(screen.getByText('Metric: this template needs a value.')).toBeInTheDocument();
    expect(screen.getByText('Nothing was prepared and no board was created.')).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('refuses a selection outside the size the template declares', async () => {
    await bind();
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Fed-batch 12' }));
    await pickMetric();
    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Aeration study');
    await userEvent.type(screen.getByRole('textbox', { name: /^Narrative/ }), 'Text.');
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(screen.getByText('Runs: at least 2 are needed; 1 given.')).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('previews the repaired binding and draws every prepared item', async () => {
    preview.mockResolvedValue(templatePreview());
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();
    expect(preview).toHaveBeenCalledWith(
      'run-comparison:v1',
      {
        run_ids: [RUN_A, RUN_B],
        acquisition_ids: null,
        metric_id: METRIC,
        experiment_id: null,
        response_id: null,
        title: 'Aeration study',
        narrative: 'The treated runs ran higher.',
      },
      expect.anything()
    );
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getByText(/Nothing is saved yet/)).toBeInTheDocument();
  });

  it('says a previewed narrative has no evidence until the template is instantiated', async () => {
    preview.mockResolvedValue(templatePreview());
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    const item = await screen.findByRole('region', {
      name: 'Prepared item: Aeration study: interpretation',
    });
    expect(
      within(item).getByText(/its citations resolve only once the template is instantiated/)
    ).toBeInTheDocument();
    expect(within(item).getByText(/It will cite Run comparison\./)).toBeInTheDocument();
  });

  it('picks a response from the chosen experiment and clears it when the experiment changes', async () => {
    list.mockResolvedValue({ schema_version: 1, templates: [studyResponseTemplate()] });
    preview.mockResolvedValue(templatePreview());
    vi.mocked(experimentsAPI.list).mockResolvedValue({
      experiments: [
        experimentFixture({ id: EXPERIMENT, name: 'Titer study' }),
        experimentFixture({ id: '30000000-0000-4000-8000-000000000002', name: 'Feed study' }),
      ],
      total: 2,
      limit: 50,
      offset: 0,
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
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() =>
      expect(preview).toHaveBeenCalledWith(
        'study-response-review:v2',
        {
          run_ids: null,
          acquisition_ids: null,
          metric_id: null,
          experiment_id: EXPERIMENT,
          response_id: RESPONSE,
          title: 'Titer review',
          narrative: 'Titer held.',
        },
        expect.anything()
      )
    );
  });

  it('names the aggregate budget that refused the whole template', async () => {
    preview.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: {
          code: 'template_budget_exceeded',
          limit: 'retained_points',
          requested: 240000,
          allowed: 120000,
        },
      })
    );
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'The whole template was refused by the aggregate retained points budget: 240000 requested against an allowance of 120000. Nothing was prepared and nothing was saved.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('names the board item limit that a blocked selection passed', async () => {
    preview.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: { code: 'template_item_limit_exceeded', requested: 27, allowed: 24 },
      })
    );
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'The selected runs fall into too many blocks: this template would place 27 items on a board that holds 24. Select runs from fewer blocks. Nothing was prepared.'
      )
    ).toBeInTheDocument();
  });

  it('names the bounded read that refused one item, in the words the artifact routes use', async () => {
    preview.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: {
          code: 'scientific_query_refused',
          refusals: [{ limit: 'series_runs', requested: 40, allowed: 12 }],
        },
      })
    );
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'This selection exceeds what one read may cover (runs in a series selection: 40 requested, 12 allowed). Narrow it and try again.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('says the whole template ran out of interactive time and prepared nothing', async () => {
    preview.mockRejectedValue(
      new APIError(503, 'Service Unavailable', {
        detail: { code: 'template_deadline_exceeded' },
      })
    );
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'The whole template spent the time one interactive read is allowed. Nothing was prepared and nothing was saved.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('shows no partial preview when a bound identity is not visible', async () => {
    preview.mockRejectedValue(new APIError(404, 'Not Found', { detail: { code: 'not_found' } }));
    await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'One bound run, experiment, metric or response is not visible in this workspace. Nothing was prepared and no board was created.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('instantiates under one idempotency key and opens the board it made', async () => {
    vi.mocked(templatesAPI.instantiate).mockResolvedValue(
      boardReceipt({ operation: 'templates.instantiate', status_code: 201 })
    );
    const router = await bind();
    await completeBinding();
    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

    await waitFor(() => expect(templatesAPI.instantiate).toHaveBeenCalled());
    expect(vi.mocked(templatesAPI.instantiate).mock.calls[0][2]).toMatch(/^ui-/);
    await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
    expect(router.history.length).toBe(2);
  });

  it('repairs a refused binding, previews it, then instantiates the board it drew', async () => {
    preview.mockResolvedValue(templatePreview());
    vi.mocked(templatesAPI.instantiate).mockResolvedValue(
      boardReceipt({ operation: 'templates.instantiate', status_code: 201 })
    );
    const router = await bind();

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Fed-batch 12' }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(screen.getByText('Runs: at least 2 are needed; 1 given.')).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('checkbox', { name: 'Fed-batch 13' }));
    await pickMetric();
    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Aeration study');
    await userEvent.type(
      screen.getByRole('textbox', { name: /^Narrative/ }),
      'The treated runs ran higher.'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));

    const drawn = await screen.findByRole('region', {
      name: 'Prepared item: Aeration study: comparison',
    });
    expect(within(drawn).getByRole('table')).toBeInTheDocument();
    expect(screen.queryByText(/at least 2 are needed/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));
    await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
    expect(templatesAPI.instantiate).toHaveBeenCalledTimes(1);
  });

  it('reports an undeclared slot the server refused and creates no board', async () => {
    vi.mocked(templatesAPI.instantiate).mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: { code: 'template_slot_unknown', slots: ['response_id'] },
      })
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
