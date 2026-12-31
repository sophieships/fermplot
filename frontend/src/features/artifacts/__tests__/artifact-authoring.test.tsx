import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  artifactRead,
  createReceipt,
  ids,
  page,
  previewRead,
  requestRead,
  saveInBackground,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { runAcquisitionPageFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { RunAcquisitionPage } from '@/lib/api/endpoints/runs';
import { ArtifactAuthoring, ArtifactEditor } from '../components/artifact-authoring';
import { emptyDraft } from '../lib/artifact-drafts';
import {
  ARTIFACTS,
  METRIC_ID,
  PREVIEW,
  REQUEST,
  stubPickers,
  unavailable,
} from './artifact-api-stub';

const signedInAs = { role: 'technician' } as const;
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const RUN_NAME = 'Fed-batch 12';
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

let api: ApiFetchStub;
const previews = () => api.requestsTo('post', PREVIEW);
const creates = () => api.requestsTo('post', ARTIFACTS);

beforeEach(() => {
  api = stubApiFetch();
  stubPickers(api);
  api.on(
    'get',
    '/api/runs/{run_id}/acquisitions',
    runAcquisitionPageFixture({
      run_id: ids.run,
      total: 2,
      acquisitions: [
        acquisition(PROBE_ACQUISITION, 'pH probe'),
        acquisition(UNLABELED_ACQUISITION, null),
      ],
    })
  );
  api.on(
    'get',
    ARTIFACTS,
    page([
      artifactRead({ title: 'Growth curve', head_materialization_id: CITED_MATERIALIZATION }),
      artifactRead({ id: ids.version, title: 'Never prepared', head_materialization_id: null }),
    ])
  );
  api.on('post', PREVIEW, previewRead(artifactFixture('timeseries-v1')));
});

async function editor(kind: Parameters<typeof emptyDraft>[0] = 'timeseries:v1') {
  const onSaved = vi.fn();
  await renderWithProviders(
    <ArtifactEditor initial={emptyDraft(kind)} onSaved={onSaved} onCancel={vi.fn()} />,
    { auth: signedInAs }
  );
  return onSaved;
}

describe('artifact authoring', () => {
  it('refuses an incomplete definition without calling the server', async () => {
    const user = userEvent.setup();
    await editor();
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('This definition is not complete:')).toBeInTheDocument();
    expect(previews()).toEqual([]);
  });

  it('sends the closed specification the fields describe', async () => {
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

    await waitFor(() => expect(previews()).toHaveLength(1));
    expect(previews()[0].body).toMatchObject({
      spec: {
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
      },
    });
  });

  it('draws the preview with the renderer the saved evidence uses', async () => {
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    expect(screen.getByText(/Nothing is saved yet/)).toBeInTheDocument();
  });

  it('reports a refused preview as preparing nothing', async () => {
    api.on('post', PREVIEW, refusal(422, { code: 'refused' }));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/nothing was prepared/)).toBeInTheDocument();
  });

  it('names the ceiling a refused selection exceeded', async () => {
    api.on(
      'post',
      PREVIEW,
      refusal(422, {
        code: 'scientific_query_refused',
        refusals: [{ limit: 'series_runs', requested: 40, allowed: 12 }],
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

  it('names the size of evidence that is barely too large for one artifact', async () => {
    api.on(
      'post',
      PREVIEW,
      refusal(413, {
        code: 'artifact_payload_too_large',
        payload_bytes: 5242881,
        max_payload_bytes: 5242880,
      })
    );
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/is 5,242,881 bytes; one artifact holds 5,242,880 bytes\./)
    ).toBeInTheDocument();
  });

  it('reports a preparation the scientific reads could not answer as saving nothing', async () => {
    api.on('post', PREVIEW, refusal(503, { code: 'scientific_read_unavailable' }));
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/scientific read service is busy and answered nothing/)
    ).toBeInTheDocument();
  });

  it('reports an unsupported preview payload rather than drawing part of it', async () => {
    api.on('post', PREVIEW, previewRead(artifactFixture('timeseries-unequal-lengths')));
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
    api.on('post', ARTIFACTS, createReceipt('artifact'));
    const user = userEvent.setup();
    const onSaved = await editor();
    await titleRun(user);
    await user.click(screen.getByRole('button', { name: 'Save artifact' }));

    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith({ artifactId: ids.artifact, requestId: null })
    );
    expect(creates()[0].headers.get('Idempotency-Key')).toMatch(/^ui-/);
  });

  it('closes on a background save and opens the artifact while it is prepared', async () => {
    api.on('post', ARTIFACTS, createReceipt('artifact_request'));
    api.on('get', REQUEST, requestRead({ state: 'queued' }));
    const user = userEvent.setup();
    const { router } = await renderWithProviders(<ArtifactAuthoring />, {
      auth: signedInAs,
      url: '/artifacts',
    });
    await user.click(screen.getByRole('button', { name: 'New artifact' }));
    const dialog = await screen.findByRole('dialog', { name: 'New artifact' });
    await titleRun(user, dialog);
    await saveInBackground(user, dialog);

    await waitFor(() => expect(router.state.location.href).toBe(`/artifacts/${ids.artifact}`));
    expect(router.history.length).toBe(2);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(creates()).toHaveLength(1);
  });

  it('does not save a second artifact when the background request cannot be read', async () => {
    api.on('post', ARTIFACTS, createReceipt('artifact_request'));
    api.on('get', REQUEST, unavailable());
    const user = userEvent.setup();
    const onSaved = await editor();
    await titleRun(user);
    const save = screen.getByRole('button', { name: 'Save artifact' });
    await user.click(save);

    expect(await screen.findByText(/link could not be loaded/)).toBeInTheDocument();
    expect(save).toBeDisabled();
    await user.click(save);
    expect(creates()).toHaveLength(1);
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('keeps Save closed when the server commits a new kind of receipt', async () => {
    const receipt = createReceipt('artifact');
    Reflect.set(receipt.result, 'kind', 'scheduled_artifact');
    api.on('post', ARTIFACTS, receipt);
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
    expect(previews()).toEqual([]);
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
    api.on('post', PREVIEW, previewRead(artifactFixture('markdown-v1')));
    const user = userEvent.setup();
    await editor('markdown:v1');
    await user.type(screen.getByLabelText('Title'), 'Findings');
    await user.type(screen.getByLabelText('Paragraph'), '<script>alert(1)</script>');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(previews()).toHaveLength(1));
    expect(previews()[0].body).toMatchObject({
      spec: {
        kind: 'markdown:v1',
        blocks: [
          { type: 'paragraph', content: [{ type: 'text', value: '<script>alert(1)</script>' }] },
        ],
      },
    });
  });

  it("picks acquisitions by name from the selected runs' time-series acquisitions", async () => {
    const user = userEvent.setup();
    await editor();
    await titleRun(user);
    await screen.findByRole('checkbox', { name: `${RUN_NAME} · Acquisition 2` });
    await user.click(screen.getByRole('checkbox', { name: `${RUN_NAME} · pH probe` }));
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(previews()).toHaveLength(1));
    const acquisitions = api.requestsTo('get', '/api/runs/{run_id}/acquisitions')[0];
    expect(acquisitions.pathParams).toEqual({ run_id: ids.run });
    expect(Object.fromEntries(acquisitions.query)).toMatchObject({
      source_kind: 'timeseries',
      limit: '200',
    });
    expect(previews()[0].body).toMatchObject({
      spec: {
        query: { run_ids: [ids.run], acquisition_ids: [PROBE_ACQUISITION] },
      },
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
    api.on('post', PREVIEW, previewRead(artifactFixture('markdown-v1')));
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
    await waitFor(() => expect(previews()).toHaveLength(1));
    expect(previews()[0].body).toMatchObject({
      spec: {
        blocks: [
          {
            type: 'paragraph',
            content: [
              { type: 'text', value: 'Titer rose ' },
              { type: 'citation', materialization_id: CITED_MATERIALIZATION, label: 'Fig 1' },
            ],
          },
        ],
      },
    });
  });
});
