import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
  chartItem,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { APIError, UnsentRequestError } from '@/lib/api/errors';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
import BoardEditorView from '../board-editor-view';
import { AddToBoard } from '../components/add-to-board';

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

const update = vi.mocked(boardsAPI.update);
const OTHER_CHART = '30000000-0000-4000-8000-000000000001';
const OTHER_MATERIALIZATION = '30000000-0000-4000-8000-000000000002';

function submitted(): BoardDocument {
  return update.mock.calls[0][1];
}

function narrativeDetail(citedMaterializationId: string) {
  return {
    data: {
      schema_version: 1 as const,
      artifact: artifactRead({
        id: boardIds.narrativeArtifact,
        kind: 'markdown:v1',
        title: 'Interpretation',
        head_materialization_id: boardIds.narrative,
      }),
      head_version: null,
      head_materialization: narrativeMaterialization(citedMaterializationId),
    },
    etag: `"artifact:${boardIds.narrativeArtifact}:1"`,
  };
}

function narrativeCreated() {
  return {
    receipt_id: boardIds.receipt,
    operation: 'artifacts.create',
    idempotency_key: 'ui-key',
    status_code: 201,
    committed_at: '2026-09-06T00:00:00Z',
    result: { kind: 'artifact' as const, id: boardIds.narrativeArtifact, record_revision: '1' },
  };
}

async function openTextCell() {
  renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
  await userEvent.click(screen.getByRole('button', { name: 'Add text' }));
  const cell = screen.getByRole('region', { name: 'New text' });
  const text = within(cell).getByRole('textbox', { name: 'Text' }) as HTMLTextAreaElement;
  return { cell, text };
}

beforeEach(() => {
  vi.clearAllMocks();
  update.mockResolvedValue(boardReceipt());
  vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
  vi.mocked(artifactsAPI.materialization).mockResolvedValue(chartMaterialization());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [
      artifactRead({
        id: OTHER_CHART,
        title: 'Second chart',
        head_materialization_id: OTHER_MATERIALIZATION,
      }),
      artifactRead({
        id: '30000000-0000-4000-8000-000000000003',
        title: 'Never prepared',
        head_materialization_id: null,
        freshness: null,
      }),
      artifactRead({
        id: boardIds.chartArtifact,
        title: 'Synthetic titer',
        head_materialization_id: boardIds.chart,
      }),
      artifactRead({
        id: boardIds.narrativeArtifact,
        kind: 'markdown:v1',
        title: 'Interpretation',
        head_materialization_id: boardIds.narrative,
      }),
    ],
    next_cursor: null,
  });
});

async function openEditor() {
  renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
  await userEvent.click(screen.getByRole('button', { name: 'Add artifact' }));
}

describe('placing a saved artifact', () => {
  it('refuses an artifact with no saved evidence and says why', async () => {
    await openEditor();
    const row = screen.getByText('Never prepared').closest('li') as HTMLElement;
    expect(within(row).getByText('No results yet')).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Add' })).toBeDisabled();
  });

  it('marks an artifact already on this board rather than placing it twice', async () => {
    await openEditor();
    const row = screen
      .getAllByText('Synthetic titer')
      .map((node) => node.closest('li'))
      .find(Boolean) as HTMLElement;
    expect(within(row).getByText('Already on this board')).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Add' })).toBeDisabled();
  });

  it('places an evidence artifact under a fresh stable key and submits it in order', async () => {
    await openEditor();
    const row = screen.getByText('Second chart').closest('li') as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));

    await screen.findByRole('article', { name: 'Board item 2: Second chart' });
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    const items = submitted().items;
    expect(items.map((item) => item.item_key)).toEqual(['comparison', 'item-1']);
    expect(items[1]).toMatchObject({
      artifact_id: OTHER_CHART,
      binding: 'current',
      pinned_materialization_id: null,
      citations: [],
    });
  });

  it('carries a narrative’s frozen pins when every cited artifact is on the board', async () => {
    vi.mocked(artifactsAPI.get).mockResolvedValue(narrativeDetail(boardIds.chart));
    await openEditor();

    const row = screen.getByText('Interpretation').closest('li') as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    expect(submitted().items[1].citations).toEqual([
      { evidence_item_key: 'comparison', materialization_id: boardIds.chart },
    ]);
  });

  it('refuses a narrative whose cited artifact is absent, and places nothing', async () => {
    vi.mocked(artifactsAPI.get).mockResolvedValue({
      ...narrativeDetail(boardIds.chart),
      data: {
        ...narrativeDetail(boardIds.chart).data,
        head_materialization: narrativeMaterialization(boardIds.chart, {
          payload: {
            ...(narrativeMaterialization().payload as Record<string, unknown>),
            citations: [
              {
                artifact_id: boardIds.foreignArtifact,
                label: 'Fig 1',
                materialization_id: OTHER_MATERIALIZATION,
                payload_hash: 'a'.repeat(64),
                version_id: boardIds.chartVersion,
              },
            ],
          },
        }),
      },
    });
    await openEditor();

    const row = screen.getByText('Interpretation').closest('li') as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));

    expect(
      await screen.findByText(
        `This narrative cites artifact ${boardIds.foreignArtifact}, which no item on this board shows. Place that evidence before rebinding.`
      )
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('article', { name: 'Board item 2: Interpretation' })
    ).not.toBeInTheDocument();
  });
});

describe('the artifact picker', () => {
  it('identifies each artifact by kind, creation date and a link to it', async () => {
    await openEditor();
    const row = screen.getByText('Second chart').closest('li') as HTMLElement;

    expect(within(row).getByRole('link', { name: 'Second chart' })).toHaveAttribute(
      'href',
      `/artifacts/${OTHER_CHART}`
    );
    expect(within(row).getByText('Time series', { exact: false })).toBeInTheDocument();
    expect(row.querySelector('time')).toHaveAttribute('datetime', '2026-09-01T00:00:00Z');
  });

  it('narrows the list to the titles matching the search', async () => {
    await openEditor();
    await userEvent.type(screen.getByLabelText('Search'), 'second');

    expect(screen.getByText('Second chart')).toBeInTheDocument();
    expect(screen.queryByText('Never prepared')).not.toBeInTheDocument();
    expect(screen.queryByText('Interpretation')).not.toBeInTheDocument();
  });

  it('says so when the search matches nothing rather than showing an empty list', async () => {
    await openEditor();
    await userEvent.type(screen.getByLabelText('Search'), 'nothing matches this');

    expect(screen.getByText('No artifact matches that search.')).toBeInTheDocument();
  });
});

describe('adding saved evidence to an existing board', () => {
  it('re-reads the board and submits its whole arrangement plus the new item', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    await chooseOption(
      await screen.findByRole('combobox', { name: /Add to board/ }),
      'Strain review',
      userEvent
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));

    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update.mock.calls[0][3]).toBe(`"board:${boardIds.board}:4"`);
    expect(submitted().items.map((item) => item.artifact_id)).toEqual([
      boardIds.chartArtifact,
      OTHER_CHART,
    ]);
    expect(await screen.findByRole('link', { name: 'Open it' })).toHaveAttribute(
      'href',
      `/boards/${boardIds.board}`
    );
  });

  it('reports a body the client refused as unsent, never as possibly committed', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    update.mockRejectedValueOnce(new UnsentRequestError('refused', []));
    update.mockResolvedValueOnce(boardReceipt());
    renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    await chooseOption(
      await screen.findByRole('combobox', { name: /Add to board/ }),
      'Strain review',
      userEvent
    );
    const add = screen.getByRole('button', { name: 'Add to board' });
    await userEvent.click(add);
    expect(
      await screen.findByText(
        'This arrangement is not one the server accepts, so nothing was sent.'
      )
    ).toBeInTheDocument();

    await userEvent.click(add);
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(update.mock.calls[1][2]).not.toBe(update.mock.calls[0][2]);
  });

  async function chooseBoardAndAdd() {
    await chooseOption(
      await screen.findByRole('combobox', { name: /Add to board/ }),
      'Strain review',
      userEvent
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));
  }

  function charts(count: number) {
    return Array.from({ length: count }, (_unused, index) =>
      chartItem({
        id: `10000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
        item_key: `chart-${index}`,
        position: index + 1,
      })
    );
  }

  it.each([1, BOARD_ITEM_LIMIT - 1])(
    'sends the kept placement again after a lost response to a board of %i items',
    async (count) => {
      const before = charts(count);
      vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
      vi.mocked(boardsAPI.get).mockImplementation(async () =>
        update.mock.calls.length === 0
          ? versionedBoard(boardDetail(before))
          : versionedBoard(
              boardDetail(
                [
                  ...before,
                  chartItem({
                    id: '10000000-0000-4000-8000-999999999999',
                    item_key: submitted().items[count].item_key,
                    artifact_id: OTHER_CHART,
                    position: count + 1,
                  }),
                ],
                { record_revision: 5 }
              )
            )
      );
      update.mockRejectedValueOnce(new APIError(502, 'Bad Gateway'));
      update.mockResolvedValueOnce(boardReceipt());
      renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

      await chooseBoardAndAdd();
      expect(await screen.findByText(/The result could not be confirmed/)).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));

      expect(await screen.findByRole('link', { name: 'Open it' })).toHaveAttribute(
        'href',
        `/boards/${boardIds.board}`
      );
      expect(update).toHaveBeenCalledTimes(2);
      const [first, retry] = update.mock.calls;
      expect(retry[0]).toBe(boardIds.board);
      expect(retry[2]).toBe(first[2]);
      expect(retry[3]).toBe(`"board:${boardIds.board}:4"`);
      expect(retry[1]).toEqual(first[1]);
      expect(retry[1].items.filter((item) => item.artifact_id === OTHER_CHART)).toHaveLength(1);
    }
  );

  it('re-reads the board under a new key once a retry is refused', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    update.mockRejectedValueOnce(new APIError(502, 'Bad Gateway'));
    update.mockRejectedValueOnce(new APIError(409, 'Conflict'));
    update.mockResolvedValueOnce(boardReceipt());
    renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    await chooseBoardAndAdd();
    await screen.findByText(/The result could not be confirmed/);
    const add = screen.getByRole('button', { name: 'Add to board' });
    await userEvent.click(add);
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(add).toBeEnabled());
    expect(boardsAPI.get).toHaveBeenCalledTimes(1);

    await userEvent.click(add);
    await screen.findByRole('link', { name: 'Open it' });
    expect(boardsAPI.get).toHaveBeenCalledTimes(2);
    expect(update.mock.calls[1][2]).toBe(update.mock.calls[0][2]);
    expect(update.mock.calls[2][2]).not.toBe(update.mock.calls[0][2]);
  });

  it('places nothing on a board already holding its limit', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail(
          Array.from({ length: BOARD_ITEM_LIMIT }, (_unused, index) =>
            chartItem({
              id: `10000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
              item_key: `chart-${index}`,
              position: index + 1,
            })
          )
        )
      )
    );
    renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    await chooseOption(
      await screen.findByRole('combobox', { name: /Add to board/ }),
      'Strain review',
      userEvent
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));

    expect(
      await screen.findByText(
        `That board already holds the ${BOARD_ITEM_LIMIT} items a board may hold. Remove one there before placing this artifact.`
      )
    ).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });

  it('says a workspace with no active board has nowhere to place the evidence', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([]));
    renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    expect(await screen.findByText(/This workspace has no active board yet/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add to board' })).not.toBeInTheDocument();
  });
});

describe('writing text in place on the board', () => {
  it('reads the Markdown into narrative blocks, cites at the cursor and places the saved pins', async () => {
    vi.mocked(artifactsAPI.create).mockResolvedValue(narrativeCreated());
    vi.mocked(artifactsAPI.get).mockResolvedValue(narrativeDetail(boardIds.chart));

    const { cell, text } = await openTextCell();
    await userEvent.type(
      text,
      '## Interpretation{Enter}{Enter}Treated ran *higher*.{Enter}{Enter}- one{Enter}- two'
    );
    const cursor = text.value.indexOf('.');
    text.setSelectionRange(cursor, cursor);
    await chooseOption(
      within(cell).getByRole('combobox', { name: 'Insert citation' }),
      '1 · Synthetic titer',
      userEvent
    );

    const preview = within(cell).getByRole('region', { name: 'Preview' });
    expect(within(preview).getByRole('heading', { name: 'Interpretation' })).toBeInTheDocument();
    expect(within(preview).getByText('higher').tagName).toBe('EM');
    expect(
      within(preview)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['one', 'two', '[1] Synthetic titer']);

    await userEvent.click(within(cell).getByRole('button', { name: 'Add to board' }));

    expect(vi.mocked(artifactsAPI.create).mock.calls[0][0]).toEqual({
      kind: 'markdown:v1',
      schema_version: 1,
      title: 'Interpretation',
      blocks: [
        { type: 'heading', level: 2, content: [{ type: 'text', value: 'Interpretation' }] },
        {
          type: 'paragraph',
          content: [
            { type: 'text', value: 'Treated ran ' },
            { type: 'emphasis', strong: false, value: 'higher' },
            { type: 'citation', materialization_id: boardIds.chart, label: null },
            { type: 'text', value: '.' },
          ],
        },
        {
          type: 'list',
          ordered: false,
          items: [[{ type: 'text', value: 'one' }], [{ type: 'text', value: 'two' }]],
        },
      ],
    });
    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(screen.queryByRole('region', { name: 'New text' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    expect(submitted().items[1]).toMatchObject({
      artifact_id: boardIds.narrativeArtifact,
      citations: [{ evidence_item_key: 'comparison', materialization_id: boardIds.chart }],
    });
  });

  it('keeps board edits made while the text saves, and holds the text still', async () => {
    let finish: (receipt: ReturnType<typeof narrativeCreated>) => void = () => undefined;
    vi.mocked(artifactsAPI.create).mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      })
    );
    vi.mocked(artifactsAPI.get).mockResolvedValue(narrativeDetail(boardIds.chart));
    const { cell, text } = await openTextCell();
    await userEvent.type(text, 'Treated ran higher.');
    await userEvent.click(within(cell).getByRole('button', { name: 'Add to board' }));

    await userEvent.type(text, ' More.');
    const title = screen.getByRole('textbox', { name: 'Title' });
    await userEvent.clear(title);
    await userEvent.type(title, 'Renamed review');
    expect(text).toHaveValue('Treated ran higher.');
    expect(screen.getByRole('button', { name: 'Save board' })).toBeDisabled();
    finish(narrativeCreated());

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Renamed review');
  });

  it('places the already saved text on retry rather than writing it twice', async () => {
    let finish: (receipt: ReturnType<typeof narrativeCreated>) => void = () => undefined;
    vi.mocked(artifactsAPI.create).mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      })
    );
    vi.mocked(artifactsAPI.get).mockResolvedValue(narrativeDetail(boardIds.chart));
    const { cell, text } = await openTextCell();
    await userEvent.type(text, 'Ran higher.');
    await chooseOption(
      within(cell).getByRole('combobox', { name: 'Insert citation' }),
      '1 · Synthetic titer',
      userEvent
    );
    await userEvent.click(within(cell).getByRole('button', { name: 'Add to board' }));
    await userEvent.click(screen.getByRole('button', { name: 'Remove from board' }));
    finish(narrativeCreated());

    expect(
      await within(cell).findByText(
        `This narrative cites artifact ${boardIds.chartArtifact}, which no item on this board shows. Place that evidence before rebinding.`
      )
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Add artifact' }));
    const row = (await screen.findByText('Synthetic titer')).closest('li') as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));
    await userEvent.click(within(cell).getByRole('button', { name: 'Add to board' }));

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(artifactsAPI.create).toHaveBeenCalledTimes(1);
  });

  it('holds archiving while text is open, until it is discarded', async () => {
    await openTextCell();

    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
    expect(
      screen.getByText('Add or discard the text before publishing or archiving.')
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(screen.getByRole('button', { name: 'Archive' })).toBeEnabled();
  });

  it('refuses to add text once the board filled while the cell was open', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail(
          Array.from({ length: BOARD_ITEM_LIMIT - 1 }, (_unused, index) =>
            chartItem({
              id: `10000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
              item_key: index === 0 ? 'comparison' : `chart-${index}`,
              position: index + 1,
            })
          )
        )
      )
    );
    const { cell, text } = await openTextCell();
    await userEvent.click(text);
    await userEvent.paste('Treated ran higher.');
    await userEvent.click(screen.getByRole('button', { name: 'Add artifact' }));
    const row = (await screen.findByText('Second chart')).closest('li') as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Add' }));
    await screen.findByRole('article', { name: 'Board item 24: Second chart' });

    await userEvent.click(within(cell).getByRole('button', { name: 'Add to board' }));

    expect(
      screen.getByText(
        'The board holds 24 items, the most it can take. Remove one before adding text.'
      )
    ).toBeInTheDocument();
    expect(artifactsAPI.create).not.toHaveBeenCalled();
  });

  it('returns the cursor after a citation that replaced the same citation', async () => {
    const { cell, text } = await openTextCell();
    await userEvent.type(text, 'Ran higher.');
    text.setSelectionRange(10, 10);
    const picker = within(cell).getByRole('combobox', { name: 'Insert citation' });
    await chooseOption(picker, '1 · Synthetic titer', userEvent);
    text.setSelectionRange(10, 20);

    await chooseOption(picker, '1 · Synthetic titer', userEvent);

    expect(text).toHaveValue('Ran higher[](cite:1).');
    expect(text).toHaveFocus();
    expect([text.selectionStart, text.selectionEnd]).toEqual([20, 20]);
  });

  it('lists a labelled citation under its label in the preview', async () => {
    const { cell, text } = await openTextCell();
    await userEvent.type(text, 'Ran higher.');
    text.setSelectionRange(10, 10);
    await chooseOption(
      within(cell).getByRole('combobox', { name: 'Insert citation' }),
      '1 · Synthetic titer',
      userEvent
    );
    text.setSelectionRange(11, 11);
    await userEvent.keyboard('Fig A');

    expect(text).toHaveValue('Ran higher[Fig A](cite:1).');
    const preview = within(cell).getByRole('region', { name: 'Preview' });
    expect(
      within(preview)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['[Fig A] Synthetic titer']);
  });

  it('numbers the preview citations in reading order and drops a deleted one', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem(),
          chartItem({
            id: '10000000-0000-4000-8000-000000000009',
            item_key: 'second',
            position: 2,
            artifact_id: OTHER_CHART,
            title: 'Second chart',
            materialization_id: OTHER_MATERIALIZATION,
          }),
        ])
      )
    );
    const { cell, text } = await openTextCell();
    const picker = within(cell).getByRole('combobox', { name: 'Insert citation' });
    await userEvent.type(text, 'Ran higher.');
    await chooseOption(picker, '1 · Synthetic titer', userEvent);
    text.setSelectionRange(0, 0);
    await chooseOption(picker, '2 · Second chart', userEvent);
    const preview = within(cell).getByRole('region', { name: 'Preview' });

    expect(text).toHaveValue('[](cite:2)Ran higher.[](cite:1)');
    expect(within(preview).getByText('Ran higher.').closest('p')).toHaveTextContent(
      '[1]Ran higher.[2]'
    );
    expect(
      within(preview)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['[1] Second chart', '[2] Synthetic titer']);

    text.setSelectionRange(21, 31);
    await userEvent.keyboard('{Backspace}');

    expect(
      within(preview)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['[1] Second chart']);
  });

  it('refuses an empty cell and writes nothing', async () => {
    await openTextCell();
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));

    expect(screen.getByText('Write some text before adding it to the board.')).toBeInTheDocument();
    expect(artifactsAPI.create).not.toHaveBeenCalled();
  });
});
