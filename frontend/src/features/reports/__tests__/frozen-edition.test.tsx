import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { APIError } from '@/lib/api/errors';
import { ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import { PublicationManifestSchema } from '@/lib/validation/reports.schema';
import { SourceStatus } from '../components/source-status';
import ReportDetailView, { FrozenEdition } from '../report-detail-view';
import { manifestFixture, versionedReport } from './report-test-fixtures';

vi.mock(
  '@/lib/api/endpoints/reports',
  () =>
    ({
      reportsAPI: { get: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/reports')>
);
vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { get: vi.fn(), materialization: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    isSwitching: false,
    principal: { principal_type: 'user', active_workspace: { role: 'technician' } },
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => true,
    error: null,
    isLoading: false,
    data: { delegated: null },
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));
beforeEach(() => {
  vi.clearAllMocks();
});

it('pairs frozen half-width items and starts a new row at a frozen page break', async () => {
  const manifest = manifestFixture();
  manifest.items.forEach((item, index) => {
    item.layout = { width: 'half', page_break_before: index === 3 };
  });
  await renderWithProviders(<FrozenEdition manifest={manifest} />);

  const edition = screen.getByRole('article', { name: 'Frozen edition' });
  expect(edition).toHaveClass('md:grid-cols-2');
  const [first, second, third, fourth] = [...edition.children];
  expect(first).not.toHaveClass('md:col-span-2');
  expect(second).not.toHaveClass('md:col-span-2');
  expect(third).toHaveClass('md:col-span-2');
  expect(fourth).toHaveClass('md:col-span-2', 'print:break-before-page');
});

describe.each(['four-kinds', 'twenty-four-items'])('shared %s document', (name) => {
  it('renders all frozen items, retained values and narrative citations without live artifact reads', async () => {
    const manifest = manifestFixture(name);
    await renderWithProviders(<FrozenEdition manifest={manifest} />);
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
    expect(artifactsAPI.get).not.toHaveBeenCalled();
    expect(artifactsAPI.materialization).not.toHaveBeenCalled();
  });
});

it('names each frozen condition and groups together runs without a condition', async () => {
  const manifest = manifestFixture();
  const [item, ...rest] = manifest.items;
  const edition = PublicationManifestSchema.parse({
    ...manifest,
    items: [{ ...item, payload: artifactFixture('timeseries-v1-conditions') }, ...rest],
  });
  await renderWithProviders(<FrozenEdition manifest={edition} />);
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

it.each([
  ['biological', 'independent'],
  ['technical', 'grouped'],
])('renders a published response table with a %s replicate', async (legacy, current) => {
  const manifest = manifestFixture();
  const item = manifest.items[1];
  const table = ResponseTablePayloadSchema.parse(item.payload);
  const [first, ...rest] = table.matrix.rows;
  const payload = {
    ...table,
    matrix: {
      ...table.matrix,
      rows: [{ ...first, unit: { ...first.unit, replicate_kind: legacy } }, ...rest],
    },
  };
  const edition = PublicationManifestSchema.parse({
    ...manifest,
    items: [manifest.items[0], { ...item, payload }, ...manifest.items.slice(2)],
  });
  await renderWithProviders(<FrozenEdition manifest={edition} />);

  const evidence = within(screen.getByRole('region', { name: 'response-table-v1 1' }));
  const matrix = within(evidence.getByRole('table'));
  expect(matrix.getByText('3 g/L-artifact')).toBeInTheDocument();
  expect(matrix.getByText('6 g/L-artifact')).toBeInTheDocument();
  expect(ResponseTablePayloadSchema.parse(payload).matrix.rows[0].unit?.replicate_kind).toBe(
    current
  );
});

it.each(['current', 'newer', 'unavailable'] as const)(
  'shows source state %s separately from immutable evidence',
  async (source_state) => {
    await renderWithProviders(
      <SourceStatus
        status={{ source_state, definition_state: 'newer', evidence_state: 'newer', reasons: [] }}
      />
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
    />
  );
  expect(screen.getByText('Run changed, Source removed')).toBeInTheDocument();
});
it('shows a failed edition read and loads the edition on retry', async () => {
  const response = versionedReport();
  vi.mocked(reportsAPI.get)
    .mockRejectedValueOnce(new APIError(503, 'Unavailable'))
    .mockResolvedValue(response);
  await renderWithProviders(<ReportDetailView publicationId={response.data.publication.id} />);
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();

  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  expect(
    await screen.findByRole('heading', { name: 'Titer study, edition 1' })
  ).toBeInTheDocument();
});
it('renders the edition at a mobile viewport with table scrolling inside the evidence', async () => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 });
  const response = versionedReport({ source_state: 'newer', reasons: ['run_changed'] });
  vi.mocked(reportsAPI.get).mockResolvedValue(response);
  await renderWithProviders(<ReportDetailView publicationId={response.data.publication.id} />);
  expect(
    await screen.findByRole('heading', { name: 'Titer study, edition 1' })
  ).toBeInTheDocument();
  const article = screen.getByRole('article', { name: 'Frozen edition' });
  expect(article).toHaveClass('grid-cols-1');
  expect(within(article).getAllByRole('heading', { level: 2 })).toHaveLength(4);
  for (const table of within(article).getAllByRole('table'))
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
  expect(screen.getByText('Sources newer')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Titer study, edition 1' })).toHaveAttribute(
    'href',
    `/boards/${response.data.manifest.board_id}`
  );
  expect(artifactsAPI.materialization).not.toHaveBeenCalled();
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
  await renderWithProviders(<FrozenEdition manifest={edition} />);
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
    await renderWithProviders(<FrozenEdition manifest={manifest} />);
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(manifest.items.length);
    if (name === 'narrative-only') expect(manifest.evidence.runs).toEqual([]);
    else expect(manifest.items[0].materialization_id).toBe(manifest.items[1].materialization_id);
  }
);
