import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  narrativeItem,
  narrativeMaterialization,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderApp } from '@/__tests__/test-app';
import { MATERIALIZATION } from '@/features/artifacts/__tests__/artifact-api-stub';
import type { BoardDocument } from '@/lib/validation/boards.schema';
import BoardEditorView from '../board-editor-view';
import { stubBoardApi } from './board-api-stub';

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));

let api: ReturnType<typeof stubBoardApi>;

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
  api.serveEvidence(
    chartMaterialization({ id: chartId }),
    narrativeMaterialization(narrativeCites, { id: narrativeId })
  );
}

/** Saves the board and reads back the arrangement it sent. */
async function saved(): Promise<BoardDocument> {
  await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
  await waitFor(() => expect(api.saves()).toHaveLength(1));
  return api.saves()[0].body;
}

beforeEach(() => {
  api = stubBoardApi();
});

async function open(narrativePosition = 2) {
  await renderApp(<BoardEditorView boardId={boardIds.board} />, { auth: { role: 'technician' } });
  await screen.findByRole('article', {
    name: `Board item ${narrativePosition}: Interpretation`,
  });
}

describe('narrative citation pins', () => {
  it('names the cited item and reports its pin as current', async () => {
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
    api.serveBoard(boardDetail([chartItem(), item]));

    await open();

    const narrative = screen.getByRole('article', { name: 'Board item 2: Interpretation' });
    expect(within(narrative).getByText('Binding unknown')).toBeInTheDocument();
    expect(within(narrative).getByText('Origin unknown')).toBeInTheDocument();
    expect(within(narrative).getByText('Citation status unknown')).toBeInTheDocument();
  });

  it('says an uncited narrative is the author’s own text', async () => {
    api.serveBoard(boardDetail([chartItem(), narrativeItem({ citations: [] })]));
    await open();

    expect(screen.getByText('This narrative cites no evidence on this board.')).toBeInTheDocument();
  });

  it('moves the chart on a refresh and leaves the citation where its author put it', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({ materialization_id: boardIds.refreshedChart }),
        narrativeItem({ citations: [pin(boardIds.chart, 'older')] }),
      ])
    );
    serve(boardIds.refreshedChart, boardIds.narrative, boardIds.chart);
    await open();

    expect(
      api.requestsTo('get', MATERIALIZATION).map(({ pathParams }) => pathParams.materialization_id)
    ).toContain(boardIds.refreshedChart);
    expect(screen.queryByText(new RegExp(boardIds.refreshedChart))).not.toBeInTheDocument();
    const citations = screen.getByRole('region', { name: 'Citations of Interpretation' });
    expect(within(citations).getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(citations).getByText(`materialization ${boardIds.chart}`)).toBeInTheDocument();
    expect(screen.getByText(/Rebinding is two explicit steps/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rebind citations' })).not.toBeInTheDocument();
  });

  it('keeps the pin through a reorder, so an edit alone never rebinds it', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({ materialization_id: boardIds.refreshedChart }),
        narrativeItem({ citations: [pin(boardIds.chart, 'older')] }),
      ])
    );
    serve(boardIds.refreshedChart, boardIds.narrative, boardIds.chart);
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );

    const document = await saved();
    expect(document.items.map((item) => item.item_key)).toEqual(['narrative', 'comparison']);
    expect(document.items[0].citations).toEqual([
      { evidence_item_key: 'comparison', materialization_id: boardIds.chart },
    ]);
  });

  it('rebinds only to the pins the narrative’s own new version froze', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({ materialization_id: boardIds.refreshedChart }),
        narrativeItem({
          materialization_id: boardIds.rewrittenNarrative,
          citations: [pin(boardIds.chart, 'older')],
        }),
      ])
    );
    serve(boardIds.refreshedChart, boardIds.rewrittenNarrative, boardIds.refreshedChart);
    await open();

    await userEvent.click(await screen.findByRole('button', { name: 'Rebind citations' }));

    expect((await saved()).items[1].citations).toEqual([
      { evidence_item_key: 'comparison', materialization_id: boardIds.refreshedChart },
    ]);
  });

  it('refuses to rebind a pin no item on this board shows, and changes nothing', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({ materialization_id: boardIds.refreshedChart }),
        narrativeItem({
          materialization_id: boardIds.rewrittenNarrative,
          citations: [pin(boardIds.chart, 'older')],
        }),
      ])
    );
    api.serveEvidence(
      chartMaterialization({ id: boardIds.refreshedChart }),
      narrativeMaterialization('11110000-0000-4000-8000-000000000000', {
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
    );
    await open();

    await userEvent.click(await screen.findByRole('button', { name: 'Rebind citations' }));
    expect(
      screen.getByText(
        `This narrative cites artifact ${boardIds.foreignArtifact}, which no item on this board shows. Place that evidence before rebinding.`
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save board' })).not.toBeInTheDocument();
    expect(api.saves()).toEqual([]);
  });

  it('drops a pin whose item is removed rather than pointing it at another item', async () => {
    api.serveBoard(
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
    );
    await open(3);

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Remove from board' })
    );

    const narrative = (await saved()).items.find((item) => item.item_key === 'narrative');
    expect(narrative?.citations).toEqual([]);
  });
});
