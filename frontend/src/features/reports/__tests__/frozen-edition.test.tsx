import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { inTurn, stubApiFetch } from '@/__tests__/fetch-stub';
import { frozenTreatments } from '@/__tests__/fixtures/treatment-comparison';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import { PublicationManifestSchema } from '@/lib/validation/reports.schema';
import { SourceStatus } from '../components/source-status';
import ReportDetailView, { FrozenEdition } from '../report-detail-view';
import { unavailable, versioned } from './report-api-stub';
import { manifestFixture, versionedReport } from './report-test-fixtures';

const signedInAs = { role: 'technician' } as const;
const EDITION = '/api/report-publications/{publication_id}';
const artifactReads = () => api.requestsTo('get', /^\/api\/artifact/);
let api: ReturnType<typeof stubApiFetch>;

vi.mock('echarts-for-react/lib/core', () => ({ default: () => <div data-testid="echarts" /> }));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));
beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
});

describe.each(['four-kinds', 'twenty-four-items'])('shared %s document', (name) => {
  it('renders all frozen items, retained values and narrative citations without live artifact reads', async () => {
    const manifest = manifestFixture(name);
    await renderWithProviders(<FrozenEdition manifest={manifest} />, { auth: signedInAs });
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(
      name === 'four-kinds' ? 4 : 24
    );
    expect(await screen.findAllByTestId('chart')).toHaveLength(name === 'four-kinds' ? 1 : 6);
    const kpi = screen.getByRole('region', { name: 'kpi-v1 1' });
    expect(within(kpi).getByRole('region', { name: 'Reported statistic' })).toHaveTextContent(
      '4.5'
    );
    const narrative = screen.getByRole('region', { name: 'markdown-v1 1' });
    expect(within(narrative).getByRole('link', { name: 'Open artifact' })).toHaveAttribute(
      'href',
      '/artifacts/ea55f98a-6f22-424d-b224-df6ed205cf3b'
    );
    expect(artifactReads()).toEqual([]);
  });
});

it('names each frozen condition and groups together runs without a condition', async () => {
  const manifest = manifestFixture();
  const [item, ...rest] = manifest.items;
  const edition = PublicationManifestSchema.parse({
    ...manifest,
    items: [{ ...item, payload: artifactFixture('timeseries-v1-conditions') }, ...rest],
  });
  await renderWithProviders(<FrozenEdition manifest={edition} />, { auth: signedInAs });
  const chart = within(screen.getByRole('region', { name: 'timeseries-v1 1' }));

  expect(
    within(
      chart.getByRole('group', { name: 'Temperature: 25 dimensionless · pH: 8 dimensionless' })
    ).getByRole('button', { name: 'Artifact run 0' })
  ).toBeInTheDocument();
  expect(
    within(
      chart.getByRole('group', { name: 'Temperature: 30 dimensionless · pH: 6 dimensionless' })
    ).getByRole('button', { name: 'Artifact run 1' })
  ).toBeInTheDocument();
  expect(
    within(chart.getByRole('group', { name: 'No condition' })).getByRole('button', {
      name: 'Artifact run 2',
    })
  ).toBeInTheDocument();
});

it.each(['current', 'newer', 'unavailable'] as const)(
  'shows source state %s separately from immutable evidence',
  async (source_state) => {
    await renderWithProviders(
      <SourceStatus
        status={{ source_state, definition_state: 'newer', evidence_state: 'newer', reasons: [] }}
      />,
      { auth: signedInAs }
    );
    expect(screen.getByText(`Sources ${source_state}`)).toBeInTheDocument();
    expect(screen.getByText(/Newer definitions available/)).toBeInTheDocument();
    expect(screen.getByText(/Newer evidence available/)).toBeInTheDocument();
  }
);
it('lists the reasons sources moved in words', async () => {
  await renderWithProviders(
    <SourceStatus
      status={{
        source_state: 'newer',
        definition_state: 'current',
        evidence_state: 'newer',
        reasons: ['run_changed', 'source_removed'],
      }}
    />,
    { auth: signedInAs }
  );
  expect(screen.getByText('Run changed, Source removed')).toBeInTheDocument();
});
it('shows a failed edition read and loads the edition on retry', async () => {
  const response = versionedReport();
  api.on('get', EDITION, inTurn(unavailable(), versioned(response)));
  await renderWithProviders(<ReportDetailView publicationId={response.data.publication.id} />, {
    auth: signedInAs,
  });
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();

  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  expect(
    await screen.findByRole('heading', { name: 'Titer study, edition 1' })
  ).toBeInTheDocument();
});
it('shows the edition and links to its board when sources are newer', async () => {
  const response = versionedReport({ source_state: 'newer', reasons: ['run_changed'] });
  api.on('get', EDITION, versioned(response));
  await renderWithProviders(<ReportDetailView publicationId={response.data.publication.id} />, {
    auth: signedInAs,
  });
  expect(
    await screen.findByRole('heading', { name: 'Titer study, edition 1' })
  ).toBeInTheDocument();
  const article = screen.getByRole('article', { name: 'Frozen edition' });
  expect(within(article).getAllByRole('heading', { level: 2 })).toHaveLength(4);
  expect(screen.getByText('Sources newer')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Titer study, edition 1' })).toHaveAttribute(
    'href',
    `/boards/${response.data.manifest.board_id}`
  );
  expect(artifactReads()).toEqual([]);
});
it('accepts the current manifest fields recorded by the backend publication test', async () => {
  const manifest = manifestFixture();
  const narrative = manifest.items[3];
  const citation = narrative.payload.citations as {
    artifact_id: string;
    version_id: string;
    materialization_id: string;
    payload_hash: string;
    label: string;
  }[];
  const edition = PublicationManifestSchema.parse({
    ...manifest,
    items: manifest.items.map((item, index) => ({
      ...item,
      ...(index === 0
        ? {
            artifact_id: citation[0].artifact_id,
            version_id: citation[0].version_id,
            materialization_id: citation[0].materialization_id,
          }
        : {}),
      caption: index === 0 ? 'Titer over time' : null,
      author: manifest.publisher,
      authorship: 'human',
      input_manifest_id: manifest.publication_id,
      citations: index === 3 ? [{ ...citation[0], evidence_item_key: 'timeseries-v1-1' }] : [],
      coverage: index === 1 ? { cells: 2, cells_with_result: 2, cells_missing: 0 } : null,
    })),
  });
  await renderWithProviders(<FrozenEdition manifest={edition} />, { auth: signedInAs });
  expect(screen.getByText('Titer over time')).toBeInTheDocument();
  expect(screen.getByText('Coverage: 2 of 2 cells have results; 0 missing.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Fig 1' })).toHaveAttribute(
    'href',
    '#item-timeseries-v1-1'
  );
  const item = screen.getByRole('region', { name: 'timeseries-v1 1' });
  const captured = within(item).getByText(/^Captured/);
  expect(captured.querySelector('time')).toHaveAttribute('datetime', '2026-09-06T11:00:00Z');
});

it.each(['narrative-only', 'repeated-materialization'])(
  'loads and renders the shared %s manifest',
  async (name) => {
    const manifest = manifestFixture(name);
    await renderWithProviders(<FrozenEdition manifest={manifest} />, { auth: signedInAs });
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(manifest.items.length);
    if (name === 'narrative-only') expect(manifest.evidence.runs).toEqual([]);
    else expect(manifest.items[0].materialization_id).toBe(manifest.items[1].materialization_id);
  }
);

it('draws a published treatment comparison from the edition alone', async () => {
  const manifest = manifestFixture();
  const edition = PublicationManifestSchema.parse({
    ...manifest,
    items: manifest.items.map((item) =>
      item.payload.kind === 'timeseries:v1'
        ? { ...item, kind: 'treatment_comparison:v1', payload: frozenTreatments() }
        : item
    ),
  });
  await renderWithProviders(<FrozenEdition manifest={edition} />, { auth: signedInAs });

  const item = within(screen.getByRole('region', { name: 'timeseries-v1 1' }));
  await waitFor(() => expect(item.getAllByTestId('echarts')).toHaveLength(2));
  const table = within(item.getByRole('region', { name: 'Treatment summary' }));
  expect(table.getByRole('row', { name: /^High feed 2/ })).toHaveTextContent('5.25 g/L');
  await userEvent.click(item.getByText('Show data: Readings at requested times'));
  expect(item.getByRole('row', { name: /FP-510-R05.*Nearest value too far/ })).toBeVisible();
  expect(artifactReads()).toHaveLength(0);
  expect(api.requestsTo('post', '/api/runs/compare')).toHaveLength(0);
});
