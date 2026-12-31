import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture, comparisonFromSeriesFixture } from '@/__tests__/artifact-fixtures';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import {
  createReceipt,
  requestRead,
  saveInBackground,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { runAcquisitionPageFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities, writableArtifacts } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { SaveEvidenceDialog } from '@/features/boards/components/save-evidence-dialog';
import type { ArtifactReceipt } from '@/lib/api/endpoints/artifacts';
import { SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';
import type { CompareAlignment } from '../lib/compare-alignment';
import { compareEvidenceDraft } from '../lib/compare-evidence';

const signedInAs = { role: 'technician' } as const;
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const ARTIFACTS = '/api/artifacts';
const PREVIEW = '/api/artifacts/preview';
const REQUESTS = '/api/artifact-materialization-requests';
const REQUEST = '/api/artifact-materialization-requests/{request_id}';
const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
const runIds = payload.series.map((series) => series.run_id);
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

const comparison = comparisonFromSeriesFixture(payload);

const requestPage = (request: ReturnType<typeof requestRead>) => ({
  schema_version: 1 as const,
  items: [request],
  next_cursor: null,
});
const created = () => api.requestsTo('post', ARTIFACTS);
let api: ApiFetchStub;

function prepareInBackground(state: 'running' | 'succeeded') {
  api.on('post', ARTIFACTS, createReceipt('artifact_request'));
  api.on('get', REQUEST, requestRead({ state: 'queued' }));
  api.on('get', REQUESTS, requestPage(requestRead({ state })));
}

function expectArtifactLink(dialog: HTMLElement) {
  expect(within(dialog).getByRole('link', { name: 'Open artifact' })).toHaveAttribute(
    'href',
    '/artifacts/11111111-1111-4111-8111-111111111111'
  );
}

function compareHandoff(alignment: CompareAlignment, displayed = comparison) {
  const handoff = compareEvidenceDraft({
    runIds,
    comparison: displayed,
    alignment,
    runNames: new Map(runIds.map((runId, index) => [runId, `ECP101-U0${index + 1}`])),
    metricNames: ['Product concentration', 'Dry cell weight'],
    xDomain: alignment === 'clock' ? null : [0, 48],
    showInvalidated: false,
    units: 'strict',
    eventBands: [],
  });
  if (!handoff) throw new Error('Expected a saveable comparison');
  return handoff;
}

async function openDialog(alignment: CompareAlignment = 'inoculation', edited = false) {
  const user = userEvent.setup();
  await renderWithProviders(
    <SaveEvidenceDialog
      build={() => {
        const handoff = compareHandoff(alignment);
        return edited ? { ...handoff, summary: null } : handoff;
      }}
    />,
    { auth: signedInAs }
  );
  await user.click(await screen.findByRole('button', { name: 'Save as artifact' }));
  const dialog = await screen.findByRole('dialog', { name: 'Save as artifact' });
  await within(dialog).findByRole('button', { name: 'Cancel' });
  return { user, dialog };
}

beforeEach(() => {
  api = stubApiFetch();
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({ workspaceId: 'w', capabilities: { artifacts: writableArtifacts } })
  );
  api.on('get', '/api/runs', { limit: 50, offset: 0, runs: [], total: 0 });
  api.on(
    'get',
    '/api/runs/{run_id}/acquisitions',
    runAcquisitionPageFixture({ run_id: runIds[0], acquisitions: [] })
  );
  api.on('get', '/api/metric-types/selected', { metrics: [], catalogue_epoch: '1' });
  api.on('get', '/api/boards', { schema_version: 1, items: [], next_cursor: null });
});

describe('saving a Compare view as an artifact', () => {
  it('asks for a title and shows the selection by name, never by id', async () => {
    const { dialog } = await openDialog();
    expect(within(dialog).getAllByRole('textbox')).toHaveLength(1);
    expect(within(dialog).getByLabelText('Title')).toHaveValue('Product concentration +1 · 2 runs');
    const summary = within(dialog).getByLabelText('What will be saved');
    expect(within(summary).getByText('ECP101-U01')).toBeInTheDocument();
    expect(within(summary).getByText('Dry cell weight')).toBeInTheDocument();
    expect(within(summary).getByText('0–48 h')).toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(UUID);
    expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument();
  });

  it.each([
    { id: 'inoculation', label: 'Align to inoculation' },
    { id: 'induction', label: 'Align to induction' },
    { id: 'clock', label: 'Clock time' },
  ] as const)('shows the page alignment "$label"', async ({ id, label }) => {
    const { dialog } = await openDialog(id);
    expect(within(dialog).getByText(label)).toBeInTheDocument();
  });

  it('previews the charts beside the form without technical text', async () => {
    api.on('post', PREVIEW, {
      schema_version: 1,
      kind: 'timeseries:v1',
      definition_hash: 'b'.repeat(64),
      input_vector_hash: 'c'.repeat(64),
      payload: payload as unknown as Record<string, unknown>,
      payload_bytes: 568366,
      warnings: [],
      renderer_profile: 'interactive-v1',
      renderer_build: 'artifact-payload-1',
      captured_at: '2026-09-02T00:00:00Z',
    });
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Preview' }));

    const pane = within(dialog).getByRole('region', { name: 'Preview' });
    expect((await within(pane).findAllByTestId('chart')).length).toBeGreaterThan(0);
    expect(within(dialog).getByLabelText('Title')).toBeVisible();
    expect(dialog.textContent).not.toMatch(/568366|bytes|interactive-v1|artifact-payload-1/);
    expect(dialog.textContent).not.toMatch(UUID);
  });

  it('prepares in the background and links to the artifact while preparation runs', async () => {
    prepareInBackground('running');
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await within(dialog).findByText(/Preparation is still running/)).toBeInTheDocument();
    expect(created()[0].body).toMatchObject({ spec: { kind: 'timeseries:v1' } });
    expect(created()[0].headers.get('Idempotency-Key')).toEqual(expect.stringMatching(/^ui-/));
    expectArtifactLink(dialog);
  });

  it('shows the stale-capture refusal when the requested background save is refused', async () => {
    api.on('post', ARTIFACTS, refusal(409, { code: 'compare_capture_inputs_changed' }));
    const user = userEvent.setup();
    await renderWithProviders(
      <SaveEvidenceDialog
        build={() =>
          compareHandoff('inoculation', {
            ...comparison,
            input_revisions: payload.input_revisions,
            event_alignment: {
              rule: 'earliest_timed_event',
              anchors: runIds.map((runId) => ({
                run_id: runId,
                event_type: 'inoculation',
                status: 'missing',
                event_id: null,
                event_ts_utc: null,
              })),
            },
          })
        }
      />,
      { auth: signedInAs }
    );
    await user.click(await screen.findByRole('button', { name: 'Save as artifact' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    const save = await dialog.findByRole('button', { name: 'Save' });
    await user.click(save);

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'The comparison inputs changed. Open the current comparison to save its evidence.'
    );
    expect(created()[0].body).toMatchObject({ spec: { compare_capture: expect.any(Object) } });
    expect(created()[0].headers.get('Idempotency-Key')).toEqual(expect.any(String));
    expect(save).toBeEnabled();
  });

  it('keeps Preview after a render the dialog cannot draw', async () => {
    api.on('post', PREVIEW, {
      schema_version: 1,
      kind: 'timeseries:v1',
      definition_hash: 'b'.repeat(64),
      input_vector_hash: 'c'.repeat(64),
      payload: { ...(payload as unknown as Record<string, unknown>), schema_version: 2 },
      payload_bytes: 10,
      warnings: [],
      renderer_profile: 'interactive-v1',
      renderer_build: 'artifact-payload-1',
      captured_at: '2026-09-02T00:00:00Z',
    });
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Preview' }));

    const pane = within(dialog).getByRole('region', { name: 'Preview' });
    expect(await within(pane).findByRole('alert')).toBeInTheDocument();
    expect(within(pane).getByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(within(pane).queryAllByTestId('chart')).toHaveLength(0);
  });

  it('closes Save while the title is empty instead of printing a schema message', async () => {
    const { user, dialog } = await openDialog();
    await user.clear(within(dialog).getByLabelText('Title'));

    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: 'Preview' })).toBeDisabled();
    expect(dialog.textContent).not.toMatch(/character\(s\)|String must contain/);
    expect(created()).toEqual([]);
  });

  it('does not create a second artifact when the saved link cannot be read', async () => {
    api.on('post', ARTIFACTS, createReceipt('artifact_request'));
    api.on('get', REQUEST, refusal(503, 'Unavailable'));
    const { user, dialog } = await openDialog();
    const save = within(dialog).getByRole('button', { name: 'Save' });
    await user.click(save);

    expect(await within(dialog).findByText(/link could not be loaded/)).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Open the Artifacts page' })).toHaveAttribute(
      'href',
      '/artifacts'
    );
    expect(save).toBeDisabled();
    await user.click(save);
    expect(created()).toHaveLength(1);
  });

  it('retries a lost save with the submitted title and key', async () => {
    prepareInBackground('succeeded');
    const lost = deferredReply<ArtifactReceipt>();
    api.on('post', ARTIFACTS, inTurn(lost.promise, createReceipt('artifact_request')));
    const { user, dialog } = await openDialog();
    const title = within(dialog).getByLabelText('Title');
    const save = within(dialog).getByRole('button', { name: 'Save' });
    await user.click(save);
    await user.type(title, ' while saving');
    await act(async () => lost.reject(new TypeError('Lost reply')));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'it will not be applied twice'
    );
    await user.type(title, ' before retrying');
    await user.click(save);

    await waitFor(() => expect(created()).toHaveLength(2));
    const [original, retried] = created().map(({ body, headers }) => ({
      body,
      key: headers.get('Idempotency-Key'),
    }));
    expect(retried).toEqual(original);
    expect(await within(dialog).findByText(/Saved and prepared/)).toBeInTheDocument();
  });

  it('opens the title again once a retried save is refused', async () => {
    api.on(
      'post',
      ARTIFACTS,
      inTurn(
        () => Promise.reject(new TypeError('Lost reply')),
        refusal(409, { code: 'compare_capture_inputs_changed' })
      )
    );
    const { user, dialog } = await openDialog();
    const title = within(dialog).getByLabelText('Title');
    const save = within(dialog).getByRole('button', { name: 'Save' });
    await user.click(save);
    await within(dialog).findByText(/it will not be applied twice/);
    await user.click(save);
    await within(dialog).findByText(/The comparison inputs changed/);

    await user.clear(title);
    await user.type(title, 'Renamed');
    await user.click(save);
    await waitFor(() => expect(created()).toHaveLength(3));
    const [original, , renamed] = created();
    expect(renamed.body).toMatchObject({ spec: { title: 'Renamed' } });
    expect(renamed.headers.get('Idempotency-Key')).not.toBe(
      original.headers.get('Idempotency-Key')
    );
  });

  it('can be cancelled while a save is unconfirmed', async () => {
    api.on('post', ARTIFACTS, () => Promise.reject(new TypeError('Lost reply')));
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    await within(dialog).findByText(/it will not be applied twice/);
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says the preparation could not be checked when the status read fails', async () => {
    api.on('post', ARTIFACTS, createReceipt('artifact_request'));
    api.on('get', REQUEST, requestRead({ state: 'queued' }));
    api.on('get', REQUESTS, new Response(null, { status: 503 }));
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await within(dialog).findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('status')).toHaveTextContent('Saved.');
    expectArtifactLink(dialog);

    api.on('get', REQUESTS, requestPage(requestRead({ state: 'succeeded' })));
    await user.click(within(dialog).getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent('Saved and prepared.')
    );
  });

  it('keeps the artifact link and shows an unknown preparation status', async () => {
    prepareInBackground('running');
    const request = requestRead();
    Reflect.set(request, 'state', 'constructor');
    api.on('get', REQUESTS, requestPage(request));
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent(
        'Saved. Preparation status unknown.'
      )
    );
    expectArtifactLink(dialog);
  });

  it('says the artifact is prepared once the background request succeeds', async () => {
    prepareInBackground('succeeded');
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent('Saved and prepared.')
    );
  });

  it('shows the preparation of a background save from the field editor and never saves twice', async () => {
    prepareInBackground('running');
    const { user, dialog } = await openDialog('inoculation', true);
    await saveInBackground(user, dialog);

    expect(await within(dialog).findByText(/Preparation is still running/)).toBeInTheDocument();
    expectArtifactLink(dialog);
    expect(within(dialog).queryByRole('button', { name: 'Save artifact' })).not.toBeInTheDocument();
    expect(created()).toHaveLength(1);
    expect(created()[0].body).toMatchObject({ spec: { kind: 'timeseries:v1' } });
    expect(created()[0].headers.get('Idempotency-Key')).toEqual(expect.stringMatching(/^ui-/));
  });
});
