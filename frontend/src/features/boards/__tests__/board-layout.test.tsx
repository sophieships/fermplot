import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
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

vi.mock('@/lib/api/endpoints/boards', () => ({
  boardsAPI: { list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), archive: vi.fn() },
  templatesAPI: { list: vi.fn(), get: vi.fn(), preview: vi.fn(), instantiate: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: { materialization: vi.fn(), list: vi.fn(), get: vi.fn(), create: vi.fn() },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

const VIEWPORTS = [1440, 1024, 375];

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

function setViewport(width: number) {
  Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: width });
  window.dispatchEvent(new Event('resize'));
}

describe.each(VIEWPORTS)('board editor at %ipx', (width) => {
  it('keeps every item, its evidence and its controls reachable in document mode', async () => {
    setViewport(width);
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Move up' })).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Citations of Interpretation' })).toBeInTheDocument();
  });

  it('lays a grid board out over twelve columns without scrolling the page sideways', async () => {
    setViewport(width);
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(boardDetail([chartItem(), narrativeItem()], { mode: 'grid' }))
    );
    const { container } = renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    const item = await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
    expect(item.className).toContain('lg:col-span-6');
    expect(item.parentElement?.className).toContain('lg:grid-cols-12');
    expect(container.querySelector('[data-slot="page-container"]')).not.toHaveClass(
      'overflow-x-auto'
    );
  });

  it('scrolls a wide retained-point table inside its own container', async () => {
    setViewport(width);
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
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />, { initialTheme });

    const narrative = await screen.findByRole('article', {
      name: 'Board item 2: Interpretation',
    });
    expect(screen.getByTitle('Stale: the unit catalogue changed')).toBeInTheDocument();
    expect(screen.getAllByText('Follows the artifact').length).toBeGreaterThan(0);
    expect(screen.getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(narrative).getByText('Written by a person')).toBeInTheDocument();

    const qualityCell = within(screen.getAllByRole('table')[0]).getAllByText('Good')[0];
    expect(qualityCell.parentElement?.textContent).toContain('✓');
  });
});
