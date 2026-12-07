import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { freshness } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  boardReceipt,
  chartItem,
  chartMaterialization,
  narrativeItem,
  narrativeMaterialization,
  runComparisonTemplate,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { createTestQueryClient } from '@/__tests__/query-client';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { APIError } from '@/lib/api/errors';
import { ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
import BoardEditorView from '../board-editor-view';
import { useBoardCommand } from '../hooks/use-board-command';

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
const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
    isSwitching: false,
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => true,
    can: () => true,
    isLoading: false,
    error: null,
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

const get = vi.mocked(boardsAPI.get);
const update = vi.mocked(boardsAPI.update);

function serveMaterializations() {
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
    id === boardIds.narrative ? narrativeMaterialization() : chartMaterialization()
  );
}

function submitted(): BoardDocument {
  return update.mock.calls[0][1];
}

beforeEach(() => {
  vi.clearAllMocks();
  session.role = 'technician';
  get.mockResolvedValue(versionedBoard());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
  serveMaterializations();
  vi.mocked(templatesAPI.list).mockResolvedValue({
    schema_version: 1,
    templates: [runComparisonTemplate()],
  });
});

async function open() {
  await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
}

describe('board editor states', () => {
  it('keys the chart runs by their frozen condition in the board legend', async () => {
    const payload = artifactFixture('timeseries-v1-conditions') as Record<string, unknown>;
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.narrative ? narrativeMaterialization() : chartMaterialization({ payload })
    );
    await open();

    const condition = await screen.findByRole('group', {
      name: 'Temperature: 25 · pH: 8',
    });
    expect(within(condition).getByRole('button', { name: 'Artifact run 0' })).toBeInTheDocument();
    expect(
      within(screen.getByRole('group', { name: 'No condition' })).getByRole('button', {
        name: 'Artifact run 2',
      })
    ).toBeInTheDocument();
  });

  it('renders only the planned factor value on a board', async () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const { matrix } = payload;
    const [row] = matrix.rows;
    const column = {
      factor_id: matrix.experiment_id,
      factor_version_id: boardIds.chartVersion,
      factor_name: 'Methanol setpoint',
      kind: 'numeric' as const,
      unit_id: row.cells[0].evidence!.output_unit!.id,
      dimensionless: false,
    };
    matrix.factor_columns = [column];
    matrix.selection.condition_kind = 'planned';
    row.unit!.conditions = [
      {
        ...column,
        id: row.id,
        kind: 'planned',
        value_numeric: '3',
        value_categorical: null,
        provenance: null,
        reason: null,
      },
    ];
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem({ kind: payload.kind })])));
    vi.mocked(artifactsAPI.materialization).mockResolvedValue(chartMaterialization({ payload }));
    await open();

    expect(await screen.findByRole('cell', { name: '3' })).toHaveTextContent(/^3$/);
  });

  it('holds a skeleton while the board is in flight', async () => {
    get.mockReturnValue(new Promise(() => undefined));
    const { container } = await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  });

  it('names the starter template a board came from by its title', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([chartItem(), narrativeItem()], {
          template: { key: 'run-comparison:v1', version: 1, hash: 'c'.repeat(64), slot: null },
        })
      )
    );
    await open();
    expect(await screen.findByText('From Run comparison with interpretation')).toBeInTheDocument();
    expect(screen.queryByText(/run-comparison/)).not.toBeInTheDocument();
  });

  it('reports an empty board rather than an empty arrangement', async () => {
    get.mockResolvedValue(versionedBoard(boardDetail([])));
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    expect(await screen.findByText(/This board holds nothing yet/)).toBeInTheDocument();
  });

  it('refuses every edit on an archived board', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([chartItem()], { state: 'archived', archived_at: '2026-09-06T00:00:00Z' })
      )
    );
    await open();

    expect(screen.getByText(/takes no further edits/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove from board' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add artifact' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
  });

  it('names the most severe freshness problem of one item and lists the rest', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({
            freshness: freshness({
              data_state: 'stale',
              definition_state: 'older_version',
              render_state: 'unsupported',
              reasons: ['run_changed'],
            }),
          }),
        ])
      )
    );
    await open();

    expect(
      screen.getByTitle(
        'Cannot display; Data changed: a consumed run changed; Shows an older version'
      )
    ).toHaveTextContent('Cannot display');
  });

  it('retains a payload written under an unknown build', async () => {
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    vi.mocked(artifactsAPI.materialization).mockResolvedValue(
      chartMaterialization({ renderer_build: 'artifact-payload-9' })
    );
    await open();
    expect(await screen.findByText(/saved by another version of fermPlot/)).toBeInTheDocument();
    expect(screen.getByText(/It is retained exactly as saved\./)).toBeInTheDocument();
  });
});

describe('board access by workspace role', () => {
  const writes = [
    'Publish',
    'Add artifact',
    'Add text',
    'Archive',
    'Move up',
    'Move down',
    'Remove from board',
  ];

  it.each(['document', 'grid'] as const)(
    'shows a viewer a %s board with no control that writes',
    async (mode) => {
      session.role = 'viewer';
      get.mockResolvedValue(versionedBoard(boardDetail(undefined, { mode })));
      await open();
      await screen.findByTestId('chart');

      expect(screen.getByRole('heading', { level: 1, name: 'Strain review' })).toBeInTheDocument();
      expect(screen.getByText('Treatment against control.')).toBeInTheDocument();
      for (const name of writes) {
        expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
      }
      expect(screen.queryAllByRole('textbox')).toEqual([]);
      expect(screen.queryAllByRole('combobox')).toEqual([]);
    }
  );

  it('shows an unfamiliar mode as read-only for a technician', async () => {
    const board = boardDetail();
    Reflect.set(board.board, 'mode', '__proto__');
    get.mockResolvedValue(versionedBoard(board));

    await open();

    expect(screen.getByText('Unknown mode')).toBeInTheDocument();
    expect(screen.getByText('Treatment against control.')).toBeInTheDocument();
    for (const name of [...writes, 'Save board']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryAllByRole('textbox')).toHaveLength(0);
    expect(screen.queryAllByRole('combobox')).toHaveLength(0);
    expect(boardsAPI.update).not.toHaveBeenCalled();
  });

  it('gives a technician every board control', async () => {
    await open();
    await screen.findByTestId('chart');

    for (const name of writes) {
      expect(screen.getAllByRole('button', { name }).length).toBeGreaterThan(0);
    }
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Strain review');
    expect(screen.getByRole('combobox', { name: 'Arrangement' })).toBeInTheDocument();
    expect(screen.getAllByRole('textbox', { name: 'Caption' }).length).toBeGreaterThan(0);
  });
});

describe('board arrangement', () => {
  it('draws each item through the shared renderer in its stored order', async () => {
    await open();
    const items = screen.getAllByRole('article');
    expect(items[0]).toHaveAccessibleName('Board item 1: Synthetic titer');
    expect(items[1]).toHaveAccessibleName('Board item 2: Interpretation');
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(within(items[0]).getByRole('table')).toBeInTheDocument();
  });

  it('reorders from the keyboard and submits the new ordinal order', async () => {
    update.mockResolvedValue(boardReceipt());
    get.mockResolvedValue(versionedBoard());
    await open();

    // The last item's Move down is disabled, so the keyboard reaches Move up past it.
    within(screen.getAllByRole('article')[1])
      .getByRole('button', { name: 'Remove from board' })
      .focus();
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toHaveAccessibleName('Move up');
    await userEvent.keyboard('{Enter}');

    const reordered = screen.getAllByRole('article');
    expect(reordered[0]).toHaveAccessibleName('Board item 1: Interpretation');
    // Move up is now disabled at the top of the list, so the keyboard falls to its sibling
    // rather than back to the document.
    expect(document.activeElement).toBe(
      within(reordered[0]).getByRole('button', { name: 'Move down' })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(submitted().items.map((item) => item.item_key)).toEqual(['narrative', 'comparison']);
  });

  it('offers no way to delete an artifact, only to remove it from the board', async () => {
    update.mockResolvedValue(boardReceipt());
    await open();

    expect(screen.queryByRole('button', { name: /Delete artifact/i })).not.toBeInTheDocument();
    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Remove from board' })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(submitted().items.map((item) => item.item_key)).toEqual(['narrative']);
  });

  it('pins an item to the evidence it currently shows', async () => {
    update.mockResolvedValue(boardReceipt());
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    await open();

    await chooseOption(
      screen.getByRole('combobox', { name: /Binding/ }),
      'Pinned evidence',
      userEvent
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());

    expect(submitted().items[0]).toMatchObject({
      binding: 'pinned',
      pinned_materialization_id: boardIds.chart,
    });
  });

  it('detaches a template item and keeps it on the board', async () => {
    update.mockResolvedValue(boardReceipt());
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({
            origin: 'template',
            template: { key: 'run-comparison:v1', version: 1, hash: 'c'.repeat(64), slot: null },
          }),
        ])
      )
    );
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Detach from template' }));
    expect(screen.getByRole('button', { name: 'Detaches on save' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(submitted().items[0].detached).toBe(true);
  });

  it('keeps the template provenance of an item that was already detached', async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([
          chartItem({
            origin: 'detached',
            template: {
              key: 'run-comparison:v1',
              version: 1,
              hash: 'c'.repeat(64),
              slot: 'comparison',
            },
          }),
        ])
      )
    );
    await open();

    expect(screen.getByText('Detached from its template')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Detach from template' })).not.toBeInTheDocument();
  });

  it('has no detach control on an item placed by hand', async () => {
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    await open();
    expect(screen.queryByRole('button', { name: 'Detach from template' })).not.toBeInTheDocument();
    expect(screen.getByText('Placed by hand')).toBeInTheDocument();
  });

  it('restores the saved arrangement on cancel without sending anything', async () => {
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    expect(screen.getAllByRole('article')[0]).toHaveAccessibleName('Board item 1: Interpretation');

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getAllByRole('article')[0]).toHaveAccessibleName('Board item 1: Synthetic titer');
    expect(update).not.toHaveBeenCalled();
  });
});

describe('board commands', () => {
  it('sends one command when the same render submits twice', async () => {
    const receipt = boardReceipt();
    let resolve!: (value: typeof receipt) => void;
    update.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        })
    );
    const client = createTestQueryClient();
    const { result } = renderHook(() => useBoardCommand(boardIds.board), {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
    const submit = result.current.update;
    const document: BoardDocument = { title: 'Board', mode: 'grid', items: [] };
    let submission!: Promise<unknown>;
    act(() => {
      submission = submit(boardIds.board, document, 'revision');
      void submit(boardIds.board, document, 'revision');
    });
    expect(update).toHaveBeenCalledTimes(1);
    await act(async () => {
      resolve(receipt);
      await submission;
    });
    expect(result.current.busy).toBe(false);
  });

  it('sends the whole document with the revision the read reported', async () => {
    update.mockResolvedValue(boardReceipt());
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update).toHaveBeenLastCalledWith(
      boardIds.board,
      expect.objectContaining({ items: expect.any(Array) }),
      expect.stringMatching(/^ui-/),
      `"board:${boardIds.board}:4"`
    );
  });

  it('reviews a version conflict instead of retrying it', async () => {
    update.mockRejectedValue(new APIError(412, 'Precondition Failed'));
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

    expect(await screen.findByText(/This board changed since it was loaded/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review the current board' })).toBeInTheDocument();
    expect(update).toHaveBeenCalledTimes(1);
  });

  it('replays one uncertain command rather than issuing a second change', async () => {
    update.mockRejectedValueOnce(new APIError(503, 'Service Unavailable'));
    update.mockResolvedValueOnce(boardReceipt());
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    const [boardId, body, key, etag] = update.mock.lastCall!;

    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(update).toHaveBeenLastCalledWith(boardId, body, key, etag);
  });

  it('refuses a second save against a revision the draft never saw', async () => {
    get.mockResolvedValueOnce(versionedBoard());
    get.mockResolvedValue(
      versionedBoard(boardDetail([chartItem(), narrativeItem()], { record_revision: 5 }))
    );
    update.mockRejectedValue(new APIError(412, 'Precondition Failed'));
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

    expect(
      await screen.findByText('Someone else changed this board. Nothing was saved.')
    ).toBeInTheDocument();
    const save = screen.getByRole('button', { name: 'Save board' });
    expect(save).toBeDisabled();
    await userEvent.click(save);
    expect(update).toHaveBeenCalledTimes(1);
  });

  it('gives a changed arrangement its own key after a lost response', async () => {
    update.mockRejectedValueOnce(new APIError(503, 'Service Unavailable'));
    update.mockResolvedValueOnce(boardReceipt());
    await open();

    const [chart] = screen.getAllByRole('article');
    await userEvent.click(within(chart).getByRole('button', { name: 'Move down' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    const [boardId, , key, etag] = update.mock.lastCall!;

    await userEvent.type(screen.getByLabelText('Title'), ' revised');
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(update).toHaveBeenLastCalledWith(
      boardId,
      expect.any(Object),
      expect.not.stringMatching(key),
      etag
    );
  });

  it('releases the retained key when the draft is cancelled', async () => {
    update.mockRejectedValueOnce(new APIError(503, 'Service Unavailable'));
    update.mockResolvedValueOnce(boardReceipt());
    await open();

    const [chart] = screen.getAllByRole('article');
    await userEvent.click(within(chart).getByRole('button', { name: 'Move down' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    const [boardId, , key, etag] = update.mock.lastCall!;

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(update).toHaveBeenLastCalledWith(
      boardId,
      expect.any(Object),
      expect.not.stringMatching(key),
      etag
    );
  });

  it('holds an unsaved draft rather than archiving what is on the screen', async () => {
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
    expect(vi.mocked(boardsAPI.archive)).not.toHaveBeenCalled();
  });

  it('offers no further item on a board already holding its limit', async () => {
    get.mockResolvedValue(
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
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    await screen.findByRole('article', { name: 'Board item 24: Synthetic titer' });

    expect(
      screen.getByText(`This board holds the ${BOARD_ITEM_LIMIT} items a board may hold.`, {
        exact: false,
      })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add artifact' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add text' })).toBeDisabled();
  });

  it.each([
    [
      422,
      { code: 'board_item_evidence_missing' },
      /has no saved evidence yet, so it cannot be shown on a board/,
    ],
    [409, { code: 'artifact_archived', item_key: 'chart' }, /The artifact for chart was archived/],
  ])('names the refusal a rejected arrangement reported (%i)', async (status, detail, message) => {
    update.mockRejectedValue(new APIError(status, 'Refused', { detail }));
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it('archives only after the user confirms, under the same revision precondition', async () => {
    vi.mocked(boardsAPI.archive).mockResolvedValue(boardReceipt({ operation: 'boards.archive' }));
    get.mockResolvedValueOnce(versionedBoard());
    get.mockResolvedValue(
      versionedBoard(
        boardDetail([chartItem(), narrativeItem()], {
          record_revision: 5,
          state: 'archived',
          archived_at: '2026-09-06T00:00:00Z',
        })
      )
    );
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Archive' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Archive this board?' });
    expect(dialog).toHaveTextContent('An archived board cannot be edited or restored.');
    expect(boardsAPI.archive).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Archive board' }));

    expect(
      await screen.findByText('This board is archived and takes no further edits.')
    ).toBeInTheDocument();
    expect(boardsAPI.archive).toHaveBeenCalledTimes(1);
    expect(boardsAPI.archive).toHaveBeenLastCalledWith(
      boardIds.board,
      expect.any(String),
      `"board:${boardIds.board}:4"`
    );
    expect(toast.success).toHaveBeenCalledWith('Board archived');
    expect(screen.queryByText(/Nothing was saved/)).not.toBeInTheDocument();
  });

  it('keeps the board active when the archive is cancelled', async () => {
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Archive' }));
    await userEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' })
    );

    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(boardsAPI.archive).not.toHaveBeenCalled();
  });

  it("does not report its own save as someone else's change while the board reloads", async () => {
    update.mockResolvedValue(boardReceipt());
    get.mockResolvedValueOnce(versionedBoard());
    get.mockResolvedValueOnce(
      versionedBoard(boardDetail([chartItem(), narrativeItem()], { record_revision: 5 }))
    );
    get.mockReturnValue(new Promise(() => undefined));
    await open();

    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Board saved'));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
    expect(screen.queryByText(/Nothing was saved/)).not.toBeInTheDocument();
  });
});

describe('agent drafts', () => {
  it("says whose credential drafted the board and that moving it on is a person's act", async () => {
    get.mockResolvedValue(
      versionedBoard(
        boardDetail(
          [
            chartItem(),
            narrativeItem({
              authorship: 'human',
              author: {
                principal_id: '00000000-0000-0000-0000-000000000200',
                principal_type: 'user',
                actor_name: 'Developer',
                credential_kind: 'delegated',
              },
            }),
          ],
          {
            authorship: 'human',
            creator: {
              principal_id: '00000000-0000-0000-0000-000000000200',
              principal_type: 'user',
              actor_name: 'Developer',
              credential_kind: 'delegated',
            },
          }
        )
      )
    );
    await open();

    expect(screen.getByTestId('agent-draft')).toHaveTextContent(
      "Drafted under an agent credential held by Developer. It stays a draft until a person has reviewed it; publishing or archiving it is that person's decision, never the agent's."
    );
    expect(screen.getAllByText('Drafted by an agent credential')).toHaveLength(2);
    await userEvent.type(screen.getByRole('textbox', { name: 'Title' }), ' revised');
    expect(screen.getByRole('button', { name: 'Save board' })).toBeEnabled();
  });
});

it('offers Publish for a saved document and disables it while the board has unsaved edits', async () => {
  await open();
  const publish = screen.getByRole('button', { name: 'Publish' });
  expect(publish).toBeEnabled();
  await userEvent.setup().type(screen.getByRole('textbox', { name: 'Title' }), ' revised');
  expect(publish).toBeDisabled();
});
it('keeps Publish on a grid board, disabled with the reason', async () => {
  get.mockResolvedValue(versionedBoard(boardDetail(undefined, { mode: 'grid' })));
  await open();
  const publish = screen.getByRole('button', { name: 'Publish' });
  expect(publish).toBeDisabled();
  expect(publish).toHaveAccessibleDescription('Only document boards can be published.');
});

it('keeps Publish when the arrangement is switched to grid before saving', async () => {
  await open();
  await chooseOption(screen.getByRole('combobox', { name: 'Arrangement' }), 'Grid', userEvent);

  expect(screen.getByRole('button', { name: 'Publish' })).toHaveAccessibleDescription(
    'Only document boards can be published. Save or cancel the changes before archiving.'
  );
  expect(screen.getByRole('button', { name: 'Archive' })).toHaveAccessibleDescription(
    'Only document boards can be published. Save or cancel the changes before archiving.'
  );
  expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
});

it('confirms a save in plain words', async () => {
  update.mockResolvedValue(boardReceipt());
  await open();
  await userEvent.type(screen.getByRole('textbox', { name: 'Title' }), ' revised');
  await userEvent.click(screen.getByRole('button', { name: 'Save board' }));

  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Board saved'));
});
