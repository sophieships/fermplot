import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture, comparisonFromSeriesFixture } from '@/__tests__/artifact-fixtures';
import {
  createReceipt,
  kindsRead,
  requestRead,
  saveInBackground,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { runAcquisitionPageFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders } from '@/__tests__/test-utils';
import { SaveEvidenceDialog } from '@/features/boards/components/save-evidence-dialog';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';
import type { CompareAlignment } from '../lib/compare-alignment';
import { compareEvidenceDraft } from '../lib/compare-evidence';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: {
        preview: vi.fn(),
        create: vi.fn(),
        kinds: vi.fn(),
        request: vi.fn(),
        requests: vi.fn(),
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
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: { metrics: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));
vi.mock('@/features/boards/components/add-to-board', () => ({ AddToBoard: () => null }));

const api = vi.mocked(artifactsAPI);
const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
const runIds = payload.series.map((series) => series.run_id);
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

const comparison = comparisonFromSeriesFixture(payload);

function prepareInBackground(state: 'running' | 'succeeded') {
  api.create.mockResolvedValue(createReceipt('artifact_request'));
  api.request.mockResolvedValue(requestRead({ state: 'queued' }));
  api.requests.mockResolvedValue({
    schema_version: 1,
    items: [requestRead({ state })],
    next_cursor: null,
  });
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
    />
  );
  await user.click(screen.getByRole('button', { name: 'Save as artifact' }));
  return { user, dialog: await screen.findByRole('dialog', { name: 'Save as artifact' }) };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.kinds.mockResolvedValue(kindsRead());
  vi.mocked(runsAPI.list).mockResolvedValue({ limit: 50, offset: 0, runs: [], total: 0 });
  vi.mocked(runsAPI.acquisitions).mockResolvedValue(
    runAcquisitionPageFixture({ run_id: runIds[0], acquisitions: [] })
  );
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({ metrics: [], catalogue_epoch: '1' });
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
    api.preview.mockResolvedValue({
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
    expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'timeseries:v1' }),
      expect.stringMatching(/^ui-/)
    );
    expectArtifactLink(dialog);
  });

  it('refuses to save when the preparation catalogue did not load', async () => {
    api.kinds.mockRejectedValue(new APIError(503, 'Unavailable'));
    const { user, dialog } = await openDialog();

    expect(
      await within(dialog).findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(api.create).not.toHaveBeenCalled();

    api.kinds.mockResolvedValue(kindsRead());
    await user.click(within(dialog).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Save' })).toBeEnabled());
  });

  it('shows the stale-capture refusal when the requested background save is refused', async () => {
    api.create.mockRejectedValueOnce(
      new APIError(409, 'Conflict', { detail: { code: 'compare_capture_inputs_changed' } })
    );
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
      />
    );
    await user.click(screen.getByRole('button', { name: 'Save as artifact' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    const save = dialog.getByRole('button', { name: 'Save' });
    await user.click(save);

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'The comparison inputs changed. Open the current comparison to save its evidence.'
    );
    expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ compare_capture: expect.any(Object) }),
      expect.any(String)
    );
    expect(save).toBeEnabled();
  });

  it.each(['__proto__', 'model:v1'])(
    'refuses to guess the preparation when the catalogue lists %s instead',
    async (kind) => {
      const read = kindsRead();
      api.kinds.mockResolvedValue({
        ...read,
        kinds: read.kinds.map((entry) =>
          entry.kind === 'timeseries:v1' ? { ...entry, kind } : entry
        ),
      } as typeof read);
      const { dialog } = await openDialog();

      expect(
        await within(dialog).findByText(
          'This view cannot be saved: the server does not list this kind of artifact. Reload the page.'
        )
      ).toBeInTheDocument();
      expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
      expect(api.create).not.toHaveBeenCalled();
    }
  );

  it('keeps Preview after a render the dialog cannot draw', async () => {
    api.preview.mockResolvedValue({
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
    expect(api.create).not.toHaveBeenCalled();
  });

  it('does not create a second artifact when the saved link cannot be read', async () => {
    api.create.mockResolvedValue(createReceipt('artifact_request'));
    api.request.mockRejectedValue(new APIError(503, 'Unavailable'));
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
    expect(api.create).toHaveBeenCalledTimes(1);
  });

  it('says the preparation could not be checked when the status read fails', async () => {
    api.create.mockResolvedValue(createReceipt('artifact_request'));
    api.request.mockResolvedValue(requestRead({ state: 'queued' }));
    api.requests.mockRejectedValue(new APIError(503, 'Unavailable'));
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await within(dialog).findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('status')).toHaveTextContent('Saved.');
    expectArtifactLink(dialog);

    api.requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'succeeded' })],
      next_cursor: null,
    });
    await user.click(within(dialog).getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent('Saved and prepared.')
    );
  });

  it('keeps the artifact link and shows an unknown preparation status', async () => {
    prepareInBackground('running');
    const request = requestRead();
    Reflect.set(request, 'state', 'constructor');
    api.requests.mockResolvedValue({ schema_version: 1, items: [request], next_cursor: null });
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
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'timeseries:v1' }),
      expect.stringMatching(/^ui-/)
    );
  });
});
