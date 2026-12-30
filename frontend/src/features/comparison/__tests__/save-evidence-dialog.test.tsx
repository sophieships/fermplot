import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture, comparisonFromSeriesFixture } from '@/__tests__/artifact-fixtures';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  createReceipt,
  requestRead,
  saveInBackground,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { runAcquisitionPageFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { SaveEvidenceDialog } from '@/features/boards/components/save-evidence-dialog';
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
const REQUESTS = '/api/artifact-materialization-requests';
const REQUEST = '/api/artifact-materialization-requests/{request_id}';
const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
const runIds = payload.series.map((series) => series.run_id);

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
  await user.click(screen.getByRole('button', { name: 'Save as artifact' }));
  return { user, dialog: await screen.findByRole('dialog', { name: 'Save as artifact' }) };
}

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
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
    await user.click(screen.getByRole('button', { name: 'Save as artifact' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    const save = dialog.getByRole('button', { name: 'Save' });
    await user.click(save);

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'The comparison inputs changed. Open the current comparison to save its evidence.'
    );
    expect(created()[0].body).toMatchObject({ spec: { compare_capture: expect.any(Object) } });
    expect(created()[0].headers.get('Idempotency-Key')).toEqual(expect.any(String));
    expect(save).toBeEnabled();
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
