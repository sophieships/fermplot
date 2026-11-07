import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  COMPARE_ALIGNMENTS,
  type CompareAlignment,
} from '@/features/comparison/lib/compare-alignment';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { SaveEvidenceDialog } from '../components/save-evidence-dialog';
import { compareEvidenceDraft } from '../lib/save-evidence';
import { ids, kindsRead, requestRead } from './artifact-test-fixtures';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: {
    preview: vi.fn(),
    create: vi.fn(),
    kinds: vi.fn(),
    request: vi.fn(),
    requests: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>);
vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), acquisitions: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);
vi.mock('@/lib/api/endpoints/response-input-discovery', () => ({
  responseInputAPI: { metrics: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>);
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
vi.mock('@/features/boards/components/add-to-board', () => ({ AddToBoard: () => null }));

const api = vi.mocked(artifactsAPI);
const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
const runIds = payload.series.map((series) => series.run_id);
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

const comparison = {
  request: { run_ids: runIds, alignment: 'relative', max_points_per_series: 250 },
  series: payload.series.map((series) => ({ descriptor: series.descriptor, downsampled: false })),
  missing_series: [],
} as unknown as RunComparisonResponse;

function receipt(kind: 'artifact' | 'artifact_request', id: string) {
  return {
    receipt_id: ids.manifest,
    operation: 'artifacts.create',
    idempotency_key: 'k',
    status_code: 201,
    committed_at: '2026-09-02T00:00:00Z',
    result: { kind, id, record_revision: '1' },
  };
}

function compareHandoff(alignment: CompareAlignment) {
  return compareEvidenceDraft({
    runIds,
    comparison,
    alignment,
    runNames: new Map(runIds.map((runId, index) => [runId, `ECP101-U0${index + 1}`])),
    metricNames: ['Product concentration', 'Dry cell weight'],
    xDomain: alignment === 'clock' ? null : [0, 48],
    showInvalidated: false,
    units: 'strict',
    eventBands: [],
  });
}

async function openDialog(alignment: CompareAlignment = 'inoculation', edited = false) {
  const user = userEvent.setup();
  renderWithProviders(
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
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0 } as never);
  vi.mocked(runsAPI.acquisitions).mockResolvedValue({ run_id: runIds[0], acquisitions: [] } as never);
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({ metrics: [] } as never);
});

describe('saving a Compare view as an artifact', () => {
  it('asks for a title and shows the selection by name, never by id', async () => {
    const { dialog } = await openDialog();
    expect(within(dialog).getAllByRole('textbox')).toHaveLength(1);
    expect(within(dialog).getByLabelText('Title')).toHaveValue(
      `Product concentration +1 · ${runIds.length} runs`
    );
    const summary = within(dialog).getByLabelText('What will be saved');
    expect(within(summary).getByText('ECP101-U01')).toBeInTheDocument();
    expect(within(summary).getByText('Dry cell weight')).toBeInTheDocument();
    expect(within(summary).getByText('0–48 h')).toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(UUID);
    expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument();
  });

  it.each(COMPARE_ALIGNMENTS)('shows the page alignment "$label"', async ({ id, label }) => {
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
    api.create.mockResolvedValue(receipt('artifact_request', ids.request));
    api.request.mockResolvedValue(requestRead({ state: 'queued' }));
    api.requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'running' })],
      next_cursor: null,
    });
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await within(dialog).findByText(/Preparation is still running/)).toBeInTheDocument();
    expect(api.create.mock.calls[0][1]).toBe('async');
    expect(within(dialog).getByRole('link', { name: 'Open artifact' })).toHaveAttribute(
      'href',
      `/artifacts/${ids.artifact}`
    );
  });

  it('refuses to save when the preparation catalogue did not load', async () => {
    api.kinds.mockRejectedValue(new APIError(503, 'Unavailable'));
    const { dialog } = await openDialog();

    expect(
      await within(dialog).findByText('This view cannot be saved: the server did not answer.')
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(api.create).not.toHaveBeenCalled();
  });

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
    api.create.mockResolvedValue(receipt('artifact_request', ids.request));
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
    api.create.mockResolvedValue(receipt('artifact_request', ids.request));
    api.request.mockResolvedValue(requestRead({ state: 'queued' }));
    api.requests.mockRejectedValue(new APIError(503, 'Unavailable'));
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent(
        'Saved. The preparation could not be checked.'
      )
    );
    expect(within(dialog).getByRole('link', { name: 'Open artifact' })).toHaveAttribute(
      'href',
      `/artifacts/${ids.artifact}`
    );
  });

  it('says the artifact is prepared once the background request succeeds', async () => {
    api.create.mockResolvedValue(receipt('artifact_request', ids.request));
    api.request.mockResolvedValue(requestRead({ state: 'queued' }));
    api.requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'succeeded' })],
      next_cursor: null,
    });
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('status')).toHaveTextContent('Saved and prepared.')
    );
  });

  it('shows the preparation of a background save from the field editor and never saves twice', async () => {
    api.create.mockResolvedValue(receipt('artifact_request', ids.request));
    api.request.mockResolvedValue(requestRead({ state: 'queued' }));
    api.requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'running' })],
      next_cursor: null,
    });
    const { user, dialog } = await openDialog('inoculation', true);
    await within(dialog).findByRole('option', { name: 'Prepare in the background' });
    await user.selectOptions(within(dialog).getByLabelText('Preparation'), 'async');
    await user.click(within(dialog).getByRole('button', { name: 'Save artifact' }));

    expect(await within(dialog).findByText(/Preparation is still running/)).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Open artifact' })).toHaveAttribute(
      'href',
      `/artifacts/${ids.artifact}`
    );
    expect(within(dialog).queryByRole('button', { name: 'Save artifact' })).not.toBeInTheDocument();
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(api.create.mock.calls[0][1]).toBe('async');
  });
});
