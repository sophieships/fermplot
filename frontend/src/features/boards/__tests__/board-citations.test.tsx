import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardDetail,
  boardIds,
  boardReceipt,
  chartItem,
  chartMaterialization,
  narrativeItem,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import type { BoardDocument } from '@/lib/validation/boards.schema';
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
vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));

const get = vi.mocked(boardsAPI.get);
const update = vi.mocked(boardsAPI.update);

const HASH = '22cbe48e68807a9cf24c1cd116d5f721e4e3f75ba0b956542c2f687e6a852535';

function pin(materializationId: string, state: 'current' | 'older') {
  return {
    evidence_item_key: 'comparison',
    artifact_id: boardIds.chartArtifact,
    version_id: boardIds.chartVersion,
    materialization_id: materializationId,
    payload_hash: HASH,
    state,
  };
}

function serve(chartId: string, narrativeId: string, narrativeCites: string) {
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
    id === narrativeId
      ? narrativeMaterialization(narrativeCites, { id: narrativeId })
      : chartMaterialization({ id: chartId })
  );
}

function submitted(): BoardDocument {
  return update.mock.calls[0][1];
}

beforeEach(() => {
  vi.clearAllMocks();
  update.mockResolvedValue(boardReceipt());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
});

async function open() {
  renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
}

describe('narrative citation pins', () => {
  it('names the cited item and reports its pin as current', async () => {
    get.mockResolvedValue(versionedBoard());
    serve(boardIds.chart, boardIds.narrative, boardIds.chart);
    await open();

    const citations = screen.getByRole('region', { name: 'Citations of Interpretation' });
    expect(within(citations).getByText('Cites current evidence')).toBeInTheDocument();
    expect(within(citations).getByText('Synthetic titer')).toBeInTheDocument();
    expect(within(citations).getByText(`materialization ${boardIds.chart}`)).toBeInTheDocument();
  });

  it('shows neutral item labels for unfamiliar binding, origin and citation status', async () => {
    const item = narrativeItem();
    Reflect.set(item, 'binding', 'constructor');
    Reflect.set(item, 'origin', '__proto__');
    Reflect.set(item.citations[0], 'state', '__proto__');
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem(), item])));
    serve(boardIds.chart, boardIds.narrative, boardIds.chart);

    await open();

    const narrative = screen.getByRole('article', { name: 'Board item 2: Interpretation' });
    expect(within(narrative).getByText('Binding unknown')).toBeInTheDocument();
    expect(within(narrative).getByText('Origin unknown')).toBeInTheDocument();
    expect(within(narrative).getByText('Citation status unknown')).toBeInTheDocument();
  });

  it('says an uncited narrative is the author’s own text', async () => {
    get.mockResolvedValue(
      versionedBoard(boardDetail([chartItem(), narrativeItem({ citations: [] })]))
    );
    serve(boardIds.chart, boardIds.narrative, boardIds.chart);
    await open();

    expect(screen.getByText('This narrative cites no evidence on this board.')).toBeInTheDocument();
  });

  it('moves the chart on a refresh and leaves the citation where its author put it', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({ materialization_id: boardIds.refreshedChart }),
          narrativeItem({ citations: [pin(boardIds.chart, 'older')] }),
        ])
      )
    );
    serve(boardIds.refreshedChart, boardIds.narrative, boardIds.chart);
    await open();

    expect(artifactsAPI.materialization).toHaveBeenCalledWith(
      boardIds.refreshedChart,
      expect.anything()
    );
    expect(screen.queryByText(new RegExp(boardIds.refreshedChart))).not.toBeInTheDocument();
    const citations = screen.getByRole('region', { name: 'Citations of Interpretation' });
    expect(within(citations).getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(citations).getByText(`materialization ${boardIds.chart}`)).toBeInTheDocument();
    expect(screen.getByText(/Rebinding is two explicit steps/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rebind citations' })).not.toBeInTheDocument();
  });

  it('keeps the pin through a reorder, so an edit alone never rebinds it', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({ materialization_id: boardIds.refreshedChart }),
          narrativeItem({ citations: [pin(boardIds.chart, 'older')] }),
        ])
      )
    );
    serve(boardIds.refreshedChart, boardIds.narrative, boardIds.chart);
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    const document = submitted();
    expect(document.items.map((item) => item.item_key)).toEqual(['narrative', 'comparison']);
    expect(document.items[0].citations).toEqual([
      { evidence_item_key: 'comparison', materialization_id: boardIds.chart },
    ]);
  });

  it('rebinds only to the pins the narrative’s own new version froze', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({ materialization_id: boardIds.refreshedChart }),
          narrativeItem({
            materialization_id: boardIds.rewrittenNarrative,
            citations: [pin(boardIds.chart, 'older')],
          }),
        ])
      )
    );
    serve(boardIds.refreshedChart, boardIds.rewrittenNarrative, boardIds.refreshedChart);
    await open();

    await userEvent.click(await screen.findByRole('button', { name: 'Rebind citations' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    expect(submitted().items[1].citations).toEqual([
      { evidence_item_key: 'comparison', materialization_id: boardIds.refreshedChart },
    ]);
  });

  it('refuses to rebind a pin no item on this board shows, and changes nothing', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({ materialization_id: boardIds.refreshedChart }),
          narrativeItem({
            materialization_id: boardIds.rewrittenNarrative,
            citations: [pin(boardIds.chart, 'older')],
          }),
        ])
      )
    );
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
      id === boardIds.rewrittenNarrative
        ? narrativeMaterialization('11110000-0000-4000-8000-000000000000', {
            id: boardIds.rewrittenNarrative,
            payload: {
              ...(narrativeMaterialization().payload as Record<string, unknown>),
              citations: [
                {
                  artifact_id: boardIds.foreignArtifact,
                  label: 'Fig 1',
                  materialization_id: '11110000-0000-4000-8000-000000000000',
                  payload_hash: HASH,
                  version_id: boardIds.chartVersion,
                },
              ],
            },
          })
        : chartMaterialization({ id: boardIds.refreshedChart })
    );
    await open();

    await userEvent.click(await screen.findByRole('button', { name: 'Rebind citations' }));
    expect(
      screen.getByText(
        `This narrative cites artifact ${boardIds.foreignArtifact}, which no item on this board shows. Place that evidence before rebinding.`
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save board' })).not.toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });

  it('drops a pin whose item is removed rather than pointing it at another item', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem(),
          chartItem({
            id: '10000000-0000-4000-8000-000000000003',
            item_key: 'second-chart',
            position: 2,
            artifact_id: boardIds.foreignArtifact,
            title: 'Another chart',
          }),
          narrativeItem({ position: 3 }),
        ])
      )
    );
    serve(boardIds.chart, boardIds.narrative, boardIds.chart);
    renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    await screen.findByRole('article', { name: 'Board item 3: Interpretation' });

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Remove from board' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    const narrative = submitted().items.find((item) => item.item_key === 'narrative');
    expect(narrative?.citations).toEqual([]);
  });
});
