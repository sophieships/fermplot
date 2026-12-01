import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  artifactRead,
  createReceipt,
  ids,
  kindsRead,
  page,
  previewRead,
  requestRead,
  saveInBackground,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseDefinition, selectedMetricFixture } from '@/__tests__/fixtures/response';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { type RunAcquisitionPage, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { ArtifactAuthoring, ArtifactEditor } from '../components/artifact-authoring';
import { emptyDraft } from '../lib/artifact-drafts';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: {
        preview: vi.fn(),
        create: vi.fn(),
        kinds: vi.fn(),
        list: vi.fn(),
        request: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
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
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const RUN_NAME = 'Fed-batch 12';
const METRIC_ID = '88888888-8888-4888-8888-888888888888';
const PROBE_ACQUISITION = '99999999-9999-4999-8999-999999999991';
const UNLABELED_ACQUISITION = '99999999-9999-4999-8999-999999999992';
const CITED_MATERIALIZATION = '77777777-7777-4777-8777-777777777777';

function acquisition(
  id: string,
  instrumentLabel: string | null
): RunAcquisitionPage['acquisitions'][number] {
  return {
    id,
    run_id: ids.run,
    source_kind: 'timeseries',
    identity_status: 'recorded',
    native_origin: { schema_version: 1, kind: 'absolute_utc' },
    instrument_label: instrumentLabel,
    channel_label: null,
    technical_replicate_label: null,
  };
}

async function pickRun(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('checkbox', { name: RUN_NAME }));
}

async function titleRun(user: ReturnType<typeof userEvent.setup>, scope = document.body) {
  await user.type(within(scope).getByLabelText('Title'), 'Titer');
  await pickRun(user);
}

const preview = vi.mocked(artifactsAPI.preview);
const create = vi.mocked(artifactsAPI.create);
const request = vi.mocked(artifactsAPI.request);
const kinds = vi.mocked(artifactsAPI.kinds);

beforeEach(() => {
  vi.clearAllMocks();
  kinds.mockResolvedValue(kindsRead());
  vi.mocked(runsAPI.list).mockResolvedValue({
    limit: 50,
    offset: 0,
    runs: [runListItemFixture({ id: ids.run, name: RUN_NAME })],
    total: 1,
  });
  vi.mocked(runsAPI.acquisitions).mockResolvedValue(
    runAcquisitionPageFixture({
      run_id: ids.run,
      total: 2,
      acquisitions: [
        acquisition(PROBE_ACQUISITION, 'pH probe'),
        acquisition(UNLABELED_ACQUISITION, null),
      ],
    })
  );
  vi.mocked(artifactsAPI.list).mockResolvedValue(
    page([
      artifactRead({ title: 'Growth curve', head_materialization_id: CITED_MATERIALIZATION }),
      artifactRead({ id: ids.version, title: 'Never prepared', head_materialization_id: null }),
    ])
  );
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [selectedMetricFixture({ id: METRIC_ID })],
    catalogue_epoch: '1',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [metricFixture('titer', 'Titer', { id: METRIC_ID })],
    total: 1,
  });
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [experimentFixture({ id: ids.experiment, name: 'Titer study' })],
    total: 1,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: {
      responses: [responseDefinition({ id: ids.response, label: 'Final titer' })],
      total: 1,
      limit: 20,
      offset: 0,
    },
    etag: '"experiment:1:1"',
  });
});

async function editor(kind: Parameters<typeof emptyDraft>[0] = 'timeseries:v1') {
  const onSaved = vi.fn();
  await renderWithProviders(
    <ArtifactEditor initial={emptyDraft(kind)} onSaved={onSaved} onCancel={vi.fn()} />
  );
  return onSaved;
}

describe('artifact authoring', () => {
  it('refuses an incomplete definition without calling the server', async () => {
    const user = userEvent.setup();
    await editor();
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('This definition is not complete:')).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('sends the closed specification the fields describe', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Find metrics' }));
    await user.click(await screen.findByRole('option', { name: /^Titer/ }));
    await user.keyboard('{Escape}');
    expect(await screen.findByRole('checkbox', { name: 'Titer' })).toBeChecked();
    await user.clear(screen.getByLabelText(/Point budget/));
    await user.type(screen.getByLabelText(/Point budget/), '250');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({
      kind: 'timeseries:v1',
      title: 'Titer',
      query: {
        kind: 'series',
        series_representation: 'acquisition-v1',
        run_ids: [ids.run],
        metric_ids: [METRIC_ID],
        point_budget: 250,
        quality: ['good', 'suspect'],
      },
    });
  });

  it('draws the preview with the renderer the saved evidence uses', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    expect(screen.getByText(/Nothing is saved yet/)).toBeInTheDocument();
  });

  it('reports a refused preview as preparing nothing', async () => {
    preview.mockRejectedValue(new APIError(422, 'Unprocessable', { detail: { code: 'refused' } }));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/nothing was prepared/)).toBeInTheDocument();
  });

  it('names the ceiling a refused selection exceeded', async () => {
    preview.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: {
          code: 'scientific_query_refused',
          refusals: [{ limit: 'series_runs', requested: 40, allowed: 12 }],
        },
      })
    );
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/runs in a series selection: 40 requested, 12 allowed/)
    ).toBeInTheDocument();
  });

  it('reports a preparation the scientific reads could not answer as saving nothing', async () => {
    preview.mockRejectedValue(
      new APIError(503, 'Service Unavailable', {
        detail: { code: 'scientific_read_unavailable' },
      })
    );
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/scientific read service is busy and answered nothing/)
    ).toBeInTheDocument();
  });

  it('offers background preparation only for a kind the catalogue supports', async () => {
    const user = userEvent.setup();
    await editor();
    const select = await screen.findByLabelText('Preparation');
    await chooseOption(select, 'Prepare in the background', user);
    expect(select).toHaveTextContent('Prepare in the background');
  });

  it('says a narrative is prepared inline instead of offering a request it would refuse', async () => {
    const user = userEvent.setup();
    await editor('markdown:v1');
    const select = await screen.findByLabelText('Preparation');
    expect(
      await screen.findByText(/Narrative artifacts cannot be prepared in the background/)
    ).toBeInTheDocument();
    await user.click(select);
    expect(await screen.findByRole('option', { name: 'Prepare now' })).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: 'Prepare in the background' })
    ).not.toBeInTheDocument();
  });

  it('reports an unsupported preview payload rather than drawing part of it', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-unequal-lengths')));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/This version of fermPlot cannot display this evidence\./)
    ).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('saves with an idempotency key and hands back the committed artifact', async () => {
    create.mockResolvedValue(createReceipt('artifact'));
    const user = userEvent.setup();
    const onSaved = await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Save artifact' }));

    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith({ artifactId: ids.artifact, requestId: null })
    );
    expect(create.mock.calls[0][1]).toBe('inline');
    expect(create.mock.calls[0][2]).toMatch(/^ui-/);
  });

  it('closes on a background save and opens the artifact while it is prepared', async () => {
    create.mockResolvedValue(createReceipt('artifact_request'));
    request.mockResolvedValue(requestRead({ state: 'queued' }));
    const user = userEvent.setup();
    const { router } = await renderWithProviders(<ArtifactAuthoring />, { url: '/artifacts' });
    await user.click(screen.getByRole('button', { name: 'New artifact' }));
    const dialog = await screen.findByRole('dialog', { name: 'New artifact' });
    await titleRun(user, dialog);
    await saveInBackground(user, dialog);

    await waitFor(() => expect(router.state.location.href).toBe(`/artifacts/${ids.artifact}`));
    expect(router.history.length).toBe(2);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(create).toHaveBeenCalledTimes(1);
    expect(create.mock.calls[0][1]).toBe('async');
  });

  it('does not save a second artifact when the background request cannot be read', async () => {
    create.mockResolvedValue(createReceipt('artifact_request'));
    request.mockRejectedValue(new APIError(503, 'Unavailable'));
    const user = userEvent.setup();
    const onSaved = await editor();
    await titleRun(user);
    const save = screen.getByRole('button', { name: 'Save artifact' });
    await user.click(save);

    expect(await screen.findByText(/link could not be loaded/)).toBeInTheDocument();
    expect(save).toBeDisabled();
    await user.click(save);
    expect(create).toHaveBeenCalledTimes(1);
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('keeps Save closed when the server commits a new kind of receipt', async () => {
    const receipt = createReceipt('artifact');
    Reflect.set(receipt.result, 'kind', 'scheduled_artifact');
    create.mockResolvedValue(receipt);
    const user = userEvent.setup();
    const onSaved = await editor();
    await titleRun(user);

    const save = screen.getByRole('button', { name: 'Save artifact' });
    await user.click(save);

    expect(await screen.findByText(/link could not be loaded/)).toBeInTheDocument();
    expect(save).toBeDisabled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('refuses a role-scoped count KPI at the form, before the request', async () => {
    const user = userEvent.setup();
    await editor('kpi:v1');
    await user.type(screen.getByLabelText('Title'), 'Eligible runs');
    await chooseOption(screen.getByLabelText('Experiment'), 'Titer study', user);
    await chooseOption(screen.getByLabelText('Response'), 'Final titer', user);
    await chooseOption(screen.getByLabelText('Statistic'), 'Eligible runs', user);
    await chooseOption(screen.getByLabelText('Sample role'), 'Treatment', user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText('sample_role: A role-scoped KPI names a descriptive statistic')
    ).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it('reorders narrative blocks from the keyboard', async () => {
    const user = userEvent.setup();
    await editor('markdown:v1');
    await user.click(screen.getByRole('button', { name: 'Add heading' }));
    await user.type(screen.getByLabelText('Paragraph'), 'The treatment ran higher.');
    await user.type(screen.getByLabelText('Heading'), 'Findings');

    const moveUp = screen.getAllByRole('button', { name: 'Move up' })[1];
    moveUp.focus();
    await user.keyboard('{Enter}');

    const legends = screen.getAllByRole('group').map((group) => group.textContent ?? '');
    expect(legends[0]).toContain('heading 1');
    expect(legends[1]).toContain('paragraph 2');
    expect(screen.getAllByRole('button', { name: 'Move up' })[0]).toBeDisabled();
  });

  it('leaves the keyboard on the block that moved', async () => {
    const user = userEvent.setup();
    await editor('markdown:v1');
    await user.click(screen.getByRole('button', { name: 'Add heading' }));
    await user.type(screen.getByLabelText('Heading'), 'Findings');

    screen.getAllByRole('button', { name: 'Move up' })[1].focus();
    await user.keyboard('{Enter}');

    const [heading] = screen.getAllByRole('group');
    expect(heading.textContent).toContain('heading 1');
    expect(within(heading).getByRole('button', { name: 'Move down' })).toHaveFocus();
  });

  it('sends a narrative as closed nodes, never as markup', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('markdown-v1')));
    const user = userEvent.setup();
    await editor('markdown:v1');
    await user.type(screen.getByLabelText('Title'), 'Findings');
    await user.type(screen.getByLabelText('Paragraph'), '<script>alert(1)</script>');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({
      kind: 'markdown:v1',
      blocks: [
        { type: 'paragraph', content: [{ type: 'text', value: '<script>alert(1)</script>' }] },
      ],
    });
  });

  it("picks acquisitions by name from the selected runs' time-series acquisitions", async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await screen.findByRole('checkbox', { name: `${RUN_NAME} · Acquisition 2` });
    await user.click(screen.getByRole('checkbox', { name: `${RUN_NAME} · pH probe` }));
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(vi.mocked(runsAPI.acquisitions).mock.calls[0].slice(0, 2)).toEqual([
      ids.run,
      { source_kind: 'timeseries', limit: 200 },
    ]);
    expect(preview.mock.calls[0][0]).toMatchObject({
      query: { run_ids: [ids.run], acquisition_ids: [PROBE_ACQUISITION] },
    });
  });

  it('drops a chosen acquisition when its run is no longer selected', async () => {
    const user = userEvent.setup();
    await editor();
    await pickRun(user);
    await user.click(await screen.findByRole('checkbox', { name: `${RUN_NAME} · pH probe` }));
    await user.click(screen.getByRole('checkbox', { name: RUN_NAME }));
    await waitFor(() =>
      expect(screen.queryAllByRole('checkbox', { name: /pH probe/ })).toHaveLength(0)
    );
    await pickRun(user);

    expect(
      await screen.findByRole('checkbox', { name: `${RUN_NAME} · pH probe` })
    ).not.toBeChecked();
  });

  it('cites a workspace artifact by title and sends its saved evidence', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('markdown-v1')));
    const user = userEvent.setup();
    await editor('markdown:v1');
    await user.type(screen.getByLabelText('Title'), 'Findings');
    await user.type(screen.getByLabelText('Paragraph'), 'Titer rose ');
    await user.click(screen.getByRole('combobox', { name: 'Cited artifacts' }));
    await screen.findByRole('option', { name: 'Growth curve' });
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'No citation',
      'Growth curve',
    ]);
    await user.click(screen.getByRole('option', { name: 'Growth curve' }));
    await user.type(screen.getByLabelText('Citation label'), 'Fig 1');
    await user.click(screen.getByRole('button', { name: 'Add citation' }));

    expect(screen.getByLabelText('Paragraph')).toHaveValue('Titer rose [Fig 1](cite:1)');
    expect(
      within(screen.getByRole('region', { name: 'Citations' })).getByRole('listitem')
    ).toHaveTextContent('[1] Growth curve');
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({
      blocks: [
        {
          type: 'paragraph',
          content: [
            { type: 'text', value: 'Titer rose ' },
            { type: 'citation', materialization_id: CITED_MATERIALIZATION, label: 'Fig 1' },
          ],
        },
      ],
    });
  });
});
