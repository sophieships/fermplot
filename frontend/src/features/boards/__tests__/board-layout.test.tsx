import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import { freshness } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  kpiItem,
  kpiMaterialization,
  narrativeItem,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import BoardEditorView from '../board-editor-view';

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
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { materialization: vi.fn(), list: vi.fn(), get: vi.fn(), create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
    id === boardIds.narrative ? narrativeMaterialization() : chartMaterialization()
  );
});

describe('board editor layout', () => {
  it('keeps every item, its evidence and its controls reachable in document mode', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Move up' })).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Citations of Interpretation' })).toBeInTheDocument();
  });

  it('names a document narrative and links to its artifact from its options', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const narrative = await screen.findByRole('article', { name: 'Board item 2: Interpretation' });

    expect(within(narrative).getByRole('heading', { name: 'Interpretation' })).toBeInTheDocument();
    const options = within(narrative).getByText('Item options').closest('details') as HTMLElement;
    expect(within(options).getByRole('link', { name: 'Open Interpretation' })).toHaveAttribute(
      'href',
      `/artifacts/${boardIds.narrativeArtifact}`
    );
  });

  it("reads as a document: no provenance, and status folded under each item's options", async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const chart = await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
    await screen.findByTestId('chart');

    expect(screen.queryByRole('region', { name: 'Provenance' })).not.toBeInTheDocument();
    const options = within(chart).getByText('Item options').closest('details');
    expect(options).not.toHaveAttribute('open');
    expect(
      within(options as HTMLElement).getByRole('combobox', { name: 'Binding' })
    ).toBeInTheDocument();
    expect(
      within(options as HTMLElement).getByRole('button', { name: 'Move up' })
    ).toBeInTheDocument();
    expect(within(chart).getByRole('textbox', { name: 'Caption' }).closest('details')).toBeNull();
  });

  it('keeps provenance and status on each card in the grid arrangement', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(boardDetail([chartItem()], { mode: 'grid' }))
    );
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const chart = await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
    await screen.findByTestId('chart');

    expect(within(chart).getByRole('region', { name: 'Provenance' })).toBeInTheDocument();
    expect(within(chart).queryByText('Item options')).not.toBeInTheDocument();
  });

  it('scrolls a wide retained-point table inside its own container', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    await screen.findByTestId('chart');

    const table = screen.getAllByRole('table')[0];
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
  });

  it('names KPI contributors by run label and keeps each full value first in a 4-column cell', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(boardDetail([kpiItem()], { mode: 'grid' }))
    );
    vi.mocked(artifactsAPI.materialization).mockResolvedValue(kpiMaterialization());
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    const kpi = await screen.findByRole('article', { name: 'Board item 1: Mean titer' });
    expect(kpi).toHaveClass('lg:col-span-4');
    const table = await within(kpi).findByRole('table');
    expect(within(kpi).getByRole('region', { name: 'Reported statistic' })).toHaveTextContent(
      'Mean — Mean - all blocks - all roles'
    );
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
    const headers = within(table)
      .getAllByRole('columnheader')
      .map((header) => header.textContent);
    expect(headers.slice(0, 2)).toEqual(['Run', 'Retained scalar(g/L-artifact)']);
    const rows = within(table)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell'));
    expect(rows.map((cells) => within(cells[0]).getByText(/^KOM510/).textContent)).toEqual([
      'KOM510-OPT03-U01',
      'KOM510-OPT03-U02',
    ]);
    expect(rows.map((cells) => cells[1].textContent)).toEqual(['12.34', '567.8']);
    expect(within(table).getByText('Control - Week 1')).toBeInTheDocument();
    expect(within(table).getByText('Treatment - Week 2')).toBeInTheDocument();
    expect(within(table).queryByText('64810e7e-e135-4bac-88bb-76d9e68a1663')).toBeNull();
  });
});

describe.each(['light', 'dark'] as const)('board editor in the %s theme', (initialTheme) => {
  it('states freshness, binding and citation state in words, never in colour alone', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({
            freshness: freshness({ data_state: 'stale', reasons: ['catalogue_changed'] }),
          }),
          narrativeItem({
            citations: [
              {
                evidence_item_key: 'comparison',
                artifact_id: boardIds.chartArtifact,
                version_id: boardIds.chartVersion,
                materialization_id: boardIds.chart,
                payload_hash: 'a'.repeat(64),
                state: 'older',
              },
            ],
          }),
        ])
      )
    );
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
      id === boardIds.narrative
        ? narrativeMaterialization()
        : chartMaterialization({ payload: flaggedSeriesFixture() })
    );
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />, { initialTheme });

    const narrative = await screen.findByRole('article', {
      name: 'Board item 2: Interpretation',
    });
    expect(screen.getByTitle('Data changed: the unit catalog changed')).toBeInTheDocument();
    expect(screen.getAllByText('Follows the artifact').length).toBeGreaterThan(0);
    expect(screen.getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(narrative).getByText('Written by a person')).toBeInTheDocument();

    const qualityCell = within(screen.getAllByRole('table')[0]).getAllByText('Suspect')[0];
    expect(qualityCell.parentElement?.textContent).toContain('!');
  });
});
