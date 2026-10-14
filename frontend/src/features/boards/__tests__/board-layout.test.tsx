import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { freshness } from '@/features/artifacts/__tests__/artifact-test-fixtures';
import BoardEditorView from '../board-editor-view';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  narrativeItem,
  narrativeMaterialization,
  versionedBoard,
} from './board-test-fixtures';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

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
vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));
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
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Move up' })).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Citations of Interpretation' })).toBeInTheDocument();
  });

  it('names a document narrative and links to its artifact from its options', async () => {
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const narrative = await screen.findByRole('article', { name: 'Board item 2: Interpretation' });

    expect(within(narrative).getByRole('heading', { name: 'Interpretation' })).toBeInTheDocument();
    const options = within(narrative).getByText('Item options').closest('details') as HTMLElement;
    expect(within(options).getByRole('link', { name: 'Open Interpretation' })).toHaveAttribute(
      'href',
      `/artifacts/${boardIds.narrativeArtifact}`
    );
  });

  it("reads as a document: no provenance, and status folded under each item's options", async () => {
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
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
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const chart = await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
    await screen.findByTestId('chart');

    expect(within(chart).getByRole('region', { name: 'Provenance' })).toBeInTheDocument();
    expect(within(chart).queryByText('Item options')).not.toBeInTheDocument();
  });

  it('scrolls a wide retained-point table inside its own container', async () => {
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    await screen.findByTestId('chart');

    const table = screen.getAllByRole('table')[0];
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
  });
});

describe.each(['light', 'dark'])('board editor in the %s theme', (initialTheme) => {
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
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />, { initialTheme });

    const narrative = await screen.findByRole('article', {
      name: 'Board item 2: Interpretation',
    });
    expect(screen.getByTitle('Data changed: the unit catalogue changed')).toBeInTheDocument();
    expect(screen.getAllByText('Follows the artifact').length).toBeGreaterThan(0);
    expect(screen.getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(narrative).getByText('Written by a person')).toBeInTheDocument();

    const qualityCell = within(screen.getAllByRole('table')[0]).getAllByText('Suspect')[0];
    expect(qualityCell.parentElement?.textContent).toContain('!');
  });
});
