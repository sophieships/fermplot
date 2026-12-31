import { focusManager } from '@tanstack/react-query';
import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { freshness } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  boardReceipt,
  chartItem,
  chartMaterialization,
  kpiItem,
  kpiMaterialization,
  narrativeItem,
  narrativeMaterialization,
} from '@/__tests__/fixtures/board-test-fixtures';
import { frozenTreatments } from '@/__tests__/fixtures/treatment-comparison';
import { testQueryWrapper } from '@/__tests__/query-client';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { BoardDetail, BoardReceipt } from '@/lib/api/endpoints/boards';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
import BoardEditorView from '../board-editor-view';
import { useBoardCommand } from '../hooks/use-board-command';
import {
  ARCHIVE_BOARD,
  BOARD,
  boardReply,
  chartItems,
  pending,
  sent,
  stubBoardApi,
  unavailable,
} from './board-api-stub';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => <div data-testid="echarts" /> }));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

let api: ReturnType<typeof stubBoardApi>;
const archives = () => api.requestsTo('post', ARCHIVE_BOARD).map(sent);

beforeEach(() => {
  api = stubBoardApi();
});

const openView = (role: TestUser['role'] = 'technician') =>
  renderApp(<BoardEditorView boardId={boardIds.board} />, { auth: { role } });

async function open(role?: TestUser['role']) {
  await openView(role);
  await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
}

const moveFirstDown = () =>
  userEvent.click(
    within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Move down' })
  );
const save = () => userEvent.click(screen.getByRole('button', { name: 'Save board' }));

/** The first arrangement sent to the board. */
async function submitted(): Promise<BoardDocument> {
  await waitFor(() => expect(api.saves()).not.toEqual([]));
  return api.saves()[0].body;
}

describe('board editor states', () => {
  it('keys the chart runs by their frozen condition in the board legend', async () => {
    const payload = artifactFixture('timeseries-v1-conditions') as Record<string, unknown>;
    api.serveEvidence(chartMaterialization({ payload }), narrativeMaterialization());
    await open();

    const condition = await screen.findByRole('group', {
      name: 'Temperature: 25 dimensionless · pH: 8 dimensionless',
    });
    expect(within(condition).getByRole('button', { name: 'Artifact run 0' })).toBeInTheDocument();
    expect(
      within(screen.getByRole('group', { name: 'No condition' })).getByRole('button', {
        name: 'Artifact run 2',
      })
    ).toBeInTheDocument();
  });

  it('shows a saved treatment comparison from its saved evidence', async () => {
    api.serveEvidence(
      chartMaterialization({ payload: frozenTreatments() }),
      narrativeMaterialization()
    );
    await open();

    const table = await screen.findByRole('region', { name: 'Treatment summary' });
    expect(within(table).getByRole('row', { name: /^High feed 2/ })).toHaveTextContent('5.25 g/L');
    await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
    expect(api.requestsTo('post', '/api/runs/compare')).toHaveLength(0);
  });

  it('holds a skeleton while the board is in flight', async () => {
    api.on('get', BOARD, pending());
    const { container } = await openView();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  });

  it('names the starter template a board came from by its title', async () => {
    api.serveBoard(
      boardDetail([chartItem(), narrativeItem()], {
        template: { key: 'run-comparison:v2', version: 2, hash: 'c'.repeat(64), slot: null },
      })
    );
    await open();
    expect(await screen.findByText('From Run comparison with interpretation')).toBeInTheDocument();
    expect(screen.queryByText(/run-comparison/)).not.toBeInTheDocument();
  });

  it('reports an empty board rather than an empty arrangement', async () => {
    api.serveBoard(boardDetail([]));
    await openView();
    expect(await screen.findByText(/This board holds nothing yet/)).toBeInTheDocument();
  });

  it('refuses every edit on an archived board', async () => {
    api.serveBoard(
      boardDetail([chartItem()], { state: 'archived', archived_at: '2026-09-06T00:00:00Z' })
    );
    await open();

    expect(screen.getByText(/takes no further edits/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove from board' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add artifact' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
  });

  it('names the most severe freshness problem of one item and lists the rest', async () => {
    api.serveBoard(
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
    );
    await open();

    expect(
      screen.getByTitle(
        'Cannot display; Data changed: a consumed run changed; Shows an older version'
      )
    ).toHaveTextContent('Cannot display');
  });

  it('retains a payload written under an unknown build', async () => {
    api.serveBoard(boardDetail([chartItem()]));
    api.serveEvidence(chartMaterialization({ renderer_build: 'artifact-payload-9' }));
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

  it('shows a viewer a board with no control that writes', async () => {
    await open('viewer');
    await screen.findByTestId('chart');

    expect(screen.getByRole('heading', { level: 1, name: 'Strain review' })).toBeInTheDocument();
    expect(screen.getByText('Treatment against control.')).toBeInTheDocument();
    for (const name of writes) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
    expect(screen.queryAllByRole('textbox')).toEqual([]);
    expect(screen.queryAllByRole('combobox')).toEqual([]);
  });

  it('gives a technician every board control', async () => {
    await open();
    await screen.findByTestId('chart');

    await screen.findByRole('button', { name: 'Publish' });
    for (const name of writes) {
      expect(screen.getAllByRole('button', { name }).length).toBeGreaterThan(0);
    }
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Strain review');
    expect(screen.getAllByRole('combobox')).toHaveLength(4);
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

    await save();
    expect((await submitted()).items.map((item) => item.item_key)).toEqual([
      'narrative',
      'comparison',
    ]);
  });

  it('offers no way to delete an artifact, only to remove it from the board', async () => {
    await open();

    expect(screen.queryByRole('button', { name: /Delete artifact/i })).not.toBeInTheDocument();
    await userEvent.click(
      within(screen.getAllByRole('article')[0]).getByRole('button', { name: 'Remove from board' })
    );

    await save();
    expect((await submitted()).items.map((item) => item.item_key)).toEqual(['narrative']);
  });

  it('pins an item to the evidence it currently shows', async () => {
    api.serveBoard(boardDetail([chartItem()]));
    await open();

    await chooseOption(
      screen.getByRole('combobox', { name: /Binding/ }),
      'Pinned evidence',
      userEvent
    );
    await save();

    expect((await submitted()).items[0]).toMatchObject({
      binding: 'pinned',
      pinned_materialization_id: boardIds.chart,
    });
  });

  it('detaches a template item and keeps it on the board', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({
          origin: 'template',
          template: { key: 'run-comparison:v2', version: 2, hash: 'c'.repeat(64), slot: null },
        }),
      ])
    );
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Detach from template' }));
    expect(screen.getByRole('button', { name: 'Detaches on save' })).toBeDisabled();

    await save();
    expect((await submitted()).items[0].detached).toBe(true);
  });

  it('keeps the template provenance of an item that was already detached', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({
          origin: 'detached',
          template: {
            key: 'run-comparison:v2',
            version: 2,
            hash: 'c'.repeat(64),
            slot: 'comparison',
          },
        }),
      ])
    );
    await open();

    expect(screen.getByText('Detached from its template')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Detach from template' })).not.toBeInTheDocument();
  });

  it('has no detach control on an item placed by hand', async () => {
    api.serveBoard(boardDetail([chartItem()]));
    await open();
    expect(screen.queryByRole('button', { name: 'Detach from template' })).not.toBeInTheDocument();
    expect(screen.getByText('Placed by hand')).toBeInTheDocument();
  });

  it('restores the saved arrangement on cancel without sending anything', async () => {
    await open();

    await moveFirstDown();
    expect(screen.getAllByRole('article')[0]).toHaveAccessibleName('Board item 1: Interpretation');

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getAllByRole('article')[0]).toHaveAccessibleName('Board item 1: Synthetic titer');
    expect(api.saves()).toEqual([]);
  });
});

describe('board commands', () => {
  it('sends one command when the same render submits twice', async () => {
    const reply = deferredReply<BoardReceipt>();
    api.on('put', BOARD, reply.promise);
    const { result } = renderHook(() => useBoardCommand(boardIds.board), {
      wrapper: testQueryWrapper(undefined, { role: 'technician' }),
    });
    const submit = result.current.update;
    const document: BoardDocument = { title: 'Board', items: [] };
    let submission!: Promise<unknown>;
    act(() => {
      submission = submit(boardIds.board, document, 'revision');
      void submit(boardIds.board, document, 'revision');
    });
    await act(async () => {
      reply.resolve(boardReceipt());
      await submission;
    });
    expect(api.saves()).toHaveLength(1);
    expect(result.current.busy).toBe(false);
  });

  it('sends the whole document with the revision the read reported', async () => {
    await open();

    await moveFirstDown();
    await save();

    await waitFor(() =>
      expect(api.saves()).toEqual([
        {
          path: `/api/boards/${boardIds.board}`,
          body: expect.objectContaining({ items: expect.any(Array) }),
          key: expect.stringMatching(/^ui-/),
          etag: `"board:${boardIds.board}:4"`,
        },
      ])
    );
  });

  it('reviews a version conflict instead of retrying it', async () => {
    const current = deferredReply<BoardDetail>();
    api.on('put', BOARD, refusal(412, 'Precondition Failed'));
    await open();
    api.on('get', BOARD, current.promise);

    await moveFirstDown();
    await save();

    expect(await screen.findByText(/This board changed since it was loaded/)).toBeInTheDocument();
    const review = screen.getByRole('button', { name: 'Review the current board' });
    await userEvent.click(review);
    expect(screen.getAllByRole('article')[0]).toHaveAccessibleName('Board item 1: Interpretation');
    await act(async () => current.resolve(boardReply(boardDetail([], { record_revision: 5 }))));
    await waitFor(() => expect(review).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Save board' })).toBeDisabled();
    await userEvent.click(review);
    expect(screen.getByText(/This board holds nothing yet/)).toBeVisible();
    expect(api.saves()).toHaveLength(1);
  });

  it('replays one uncertain command rather than issuing a second change', async () => {
    api.on('put', BOARD, inTurn(unavailable(), boardReceipt()));
    await open();

    await moveFirstDown();
    await save();
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    const [first] = api.saves();

    await userEvent.click(screen.getByRole('button', { name: 'Retry save' }));
    await waitFor(() => expect(api.saves()).toEqual([first, first]));
  });

  it('refuses a save against a revision the draft never saw', async () => {
    api.serveBoard(
      boardDetail(),
      boardDetail([chartItem(), narrativeItem()], { record_revision: 5 })
    );
    await open();

    await moveFirstDown();
    await act(async () => focusManager.onFocus());

    expect(
      await screen.findByText('Someone else changed this board. Nothing was saved.')
    ).toBeInTheDocument();
    const save = screen.getByRole('button', { name: 'Save board' });
    expect(save).toBeDisabled();
    await userEvent.click(save);
    expect(api.saves()).toEqual([]);
  });

  it('holds later edits for a separate save until the lost response is recovered', async () => {
    const user = userEvent.setup();
    api.on('put', BOARD, inTurn(unavailable(), boardReceipt()));
    await open();
    await user.type(screen.getByLabelText('Title'), ' revised');
    await user.click(screen.getByRole('button', { name: 'Save board' }));
    const retry = await screen.findByRole('button', { name: 'Retry save' });
    const [first] = api.saves();
    const caption = screen.getAllByRole('textbox', { name: 'Caption' })[0];
    await user.type(caption, ' Later.');
    expect(screen.getByRole('button', { name: 'Save board' })).toBeDisabled();

    api.serveBoard(boardDetail([], { record_revision: 6 }));
    await user.click(retry);
    await waitFor(() => expect(api.saves()).toEqual([first, first]));
    await screen.findByText(/Someone else changed this board after your save/);
    expect(caption).toHaveValue('Treatment against control. Later.');
    expect(screen.getByRole('button', { name: 'Save board' })).toBeDisabled();
  });

  it('releases the retained key when the draft is cancelled', async () => {
    api.on('put', BOARD, inTurn(unavailable(), boardReceipt()));
    await open();

    const [chart] = screen.getAllByRole('article');
    await userEvent.click(within(chart).getByRole('button', { name: 'Move down' }));
    await save();
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    const [first] = api.saves();

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await moveFirstDown();
    await save();
    await waitFor(() => expect(api.saves()).toHaveLength(2));
    const second = api.saves()[1];
    expect(second).toMatchObject({ path: first.path, etag: first.etag });
    expect(second.key).not.toBe(first.key);
  });

  it('holds an unsaved draft rather than archiving what is on the screen', async () => {
    await open();

    await moveFirstDown();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
    expect(archives()).toEqual([]);
  });

  it('offers no further item on a board already holding its limit', async () => {
    api.serveBoard(boardDetail(chartItems(BOARD_ITEM_LIMIT)));
    await openView();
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
    api.on('put', BOARD, refusal(status, detail));
    await open();

    await moveFirstDown();
    await save();

    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it('archives only after the user confirms, under the same revision precondition', async () => {
    api.on('post', ARCHIVE_BOARD, boardReceipt({ operation: 'boards.archive' }));
    api.serveBoard(
      boardDetail(),
      boardDetail([chartItem(), narrativeItem()], {
        record_revision: 5,
        state: 'archived',
        archived_at: '2026-09-06T00:00:00Z',
      })
    );
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Archive' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Archive this board?' });
    expect(dialog).toHaveTextContent('An archived board cannot be edited or restored.');
    expect(archives()).toEqual([]);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Archive board' }));

    expect(
      await screen.findByText('This board is archived and takes no further edits.')
    ).toBeInTheDocument();
    expect(archives()).toEqual([
      {
        path: `/api/boards/${boardIds.board}/archive`,
        body: null,
        key: expect.any(String),
        etag: `"board:${boardIds.board}:4"`,
      },
    ]);
    expect(toast.success).toHaveBeenCalledWith('Board archived');
    expect(screen.queryByText(/Nothing was saved/)).not.toBeInTheDocument();
  });

  it('requires fresh confirmation when another author edits during an archive dialog', async () => {
    const user = userEvent.setup();
    await open();
    api.on('post', ARCHIVE_BOARD, boardReceipt({ operation: 'boards.archive' }));
    const trigger = screen.getByRole('button', { name: 'Archive' });
    await user.click(trigger);
    const confirm = screen.getByRole('button', { name: 'Archive board' });
    api.serveBoard(boardDetail([], { title: 'Another author’s edit', record_revision: 5 }));
    await act(async () => focusManager.onFocus());
    await screen.findByText('Someone else changed this board. Nothing was saved.');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(trigger).toBeDisabled();
    await user.click(confirm);
    expect(archives()).toEqual([]);

    await user.click(screen.getByRole('button', { name: 'Review the current board' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(trigger).toBeEnabled();
    await user.click(trigger);
    await user.click(screen.getByRole('button', { name: 'Archive board' }));
    await waitFor(() =>
      expect(archives()).toEqual([
        {
          path: `/api/boards/${boardIds.board}/archive`,
          body: null,
          key: expect.any(String),
          etag: `"board:${boardIds.board}:5"`,
        },
      ])
    );
  });

  it('keeps the board active when the archive is cancelled', async () => {
    await open();

    await userEvent.click(screen.getByRole('button', { name: 'Archive' }));
    await userEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' })
    );

    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(archives()).toEqual([]);
  });

  it('keeps typing through a late save and refuses a later foreign replacement', async () => {
    const user = userEvent.setup();
    const response = deferredReply<BoardReceipt>();
    api.on(
      'put',
      BOARD,
      inTurn(
        response.promise,
        boardReceipt({ result: { kind: 'board', id: boardIds.board, record_revision: '6' } })
      )
    );
    await open();
    const title = screen.getByRole('textbox', { name: 'Title' });
    await user.type(title, ' revised');
    await user.click(screen.getByRole('button', { name: 'Save board' }));
    expect((await submitted()).title).toBe('Strain review revised');
    await user.type(title, ' ');
    api.serveBoard(boardDetail(undefined, { title: 'Strain review revised', record_revision: 5 }));
    await act(async () => response.resolve(boardReceipt()));

    await screen.findByRole('heading', { name: 'Strain review revised' });
    expect(title).toHaveValue('Strain review revised ');
    await user.type(title, 'again');
    expect(api.requestsTo('get', BOARD)).toHaveLength(2);
    expect(screen.queryByText(/Nothing was saved/)).not.toBeInTheDocument();
    api.serveBoard(boardDetail([], { title: 'Strain review revised again', record_revision: 7 }));
    await user.click(screen.getByRole('button', { name: 'Save board' }));
    await waitFor(() => expect(api.saves()).toHaveLength(2));
    expect(api.saves()[1]).toMatchObject({
      path: `/api/boards/${boardIds.board}`,
      body: { title: 'Strain review revised again' },
      key: expect.stringMatching(/^ui-/),
      etag: `"board:${boardIds.board}:5"`,
    });
    const load = await screen.findByRole('button', { name: 'Review the current board' });
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Save board' })).toBeDisabled();
    await user.click(load);
    expect(screen.getByText(/This board holds nothing yet/)).toBeVisible();
  });

  it('recovers the original save after a refetch without consuming later edits', async () => {
    const user = userEvent.setup();
    api.on('put', BOARD, inTurn(unavailable(), boardReceipt()));
    await open();
    const title = screen.getByRole('textbox', { name: 'Title' });
    await user.type(title, ' A');
    await user.click(screen.getByRole('button', { name: 'Save board' }));
    await screen.findByText(/it will not be applied twice/);
    const [first] = api.saves();
    api.serveBoard(boardDetail(undefined, { title: 'Strain review A', record_revision: 5 }));
    await act(async () => focusManager.onFocus());
    await screen.findByRole('heading', { name: 'Strain review A' });

    expect(screen.queryByText(/Nothing was saved/)).not.toBeInTheDocument();
    const retry = screen.getByRole('button', { name: 'Retry save' });
    await user.type(title, 'B');
    await user.click(retry);
    await waitFor(() => expect(api.saves()).toEqual([first, first]));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Board saved'));
    expect(title).toHaveValue('Strain review AB');
    expect(screen.getByRole('button', { name: 'Save board' })).toBeEnabled();
  });
});

describe('agent drafts', () => {
  it("says whose credential drafted the board and that moving it on is a person's act", async () => {
    api.serveBoard(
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

it('shows the replacement evidence when a following item advances before Publish', async () => {
  const fixed = chartItem({ binding: 'pinned', pinned_version_id: boardIds.chartVersion });
  api.serveBoard(boardDetail([fixed, kpiItem()]));
  api.serveEvidence(chartMaterialization(), kpiMaterialization());
  await open();
  expect(await screen.findByRole('cell', { name: '567.8' })).toBeVisible();

  const replacement = kpiMaterialization([
    { run_label: 'KOM510-OPT03-U01', value: 12.34, block_label: 'Week 1' },
    { run_label: 'KOM510-OPT03-U02', value: 42, block_label: 'Week 2' },
  ]);
  replacement.id = boardIds.refreshedChart;
  api.serveBoard(boardDetail([fixed, kpiItem({ materialization_id: replacement.id })]));
  api.serveEvidence(chartMaterialization(), replacement);
  await userEvent.click(await screen.findByRole('button', { name: 'Publish' }));
  const review = within(screen.getByRole('dialog'));
  await review.findByRole('checkbox');
  expect(review.getByRole('cell', { name: '42' })).toBeVisible();
  expect(review.getByRole('heading', { name: /Synthetic artifact titer/ })).not.toBeVisible();
});

it('offers Publish for a saved board and disables it while the board has unsaved edits', async () => {
  await open();
  const publish = await screen.findByRole('button', { name: 'Publish' });
  expect(publish).toBeEnabled();
  await userEvent.setup().type(screen.getByRole('textbox', { name: 'Title' }), ' revised');
  expect(publish).toBeDisabled();
});
it('confirms a save in plain words', async () => {
  await open();
  await userEvent.type(screen.getByRole('textbox', { name: 'Title' }), ' revised');
  await save();

  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Board saved'));
});

it('saves the width and page break from the item options', async () => {
  const user = userEvent.setup();
  await open();
  const chart = within(screen.getByRole('article', { name: 'Board item 1: Synthetic titer' }));
  await user.click(chart.getByText('Item options'));
  await chooseOption(chart.getByRole('combobox', { name: 'Width' }), 'Half width', user);
  await user.click(chart.getByRole('checkbox', { name: 'Page break before' }));
  await user.click(screen.getByRole('button', { name: 'Save board' }));

  expect((await submitted()).items[0].layout).toEqual({ width: 'half', page_break_before: true });
});
