import type { InfiniteData } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { artifactRead, page } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
  chartItem,
} from '@/__tests__/fixtures/board-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import { ARTIFACTS, unavailable } from '@/features/artifacts/__tests__/artifact-api-stub';
import type { ArtifactPage } from '@/lib/api/endpoints/artifacts';
import { BOARD_ITEM_LIMIT } from '@/lib/validation/boards.schema';
import { AddToBoard } from '../components/add-to-board';
import { BoardAddItem } from '../components/board-add-item';
import { BoardTextCell } from '../components/board-text-cell';
import { draftItem } from '../lib/board-document';
import { BOARD, BOARDS, boardReply, chartItems, stubBoardApi } from './board-api-stub';

const UNAVAILABLE = 'The server is unavailable. Try again shortly.';
const OTHER_CHART = '30000000-0000-4000-8000-000000000001';
let api: ReturnType<typeof stubBoardApi>;

beforeEach(() => {
  api = stubBoardApi();
  api.on('get', BOARDS, boardPage([boardRead()]));
  api.serveBoard(boardDetail([chartItem()]));
});

describe('adding saved evidence to an existing board', () => {
  const openAddToBoard = () =>
    renderApp(<AddToBoard artifactId={OTHER_CHART} />, { auth: { role: 'technician' } });

  async function chooseBoardAndAdd() {
    await chooseOption(
      await screen.findByRole('combobox', { name: /Add to board/ }),
      'Strain review',
      userEvent
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));
  }

  it('shows a failed board list instead of an empty workspace and lists on retry', async () => {
    api.on('get', BOARDS, inTurn(unavailable(), boardPage([boardRead()])));
    await openAddToBoard();
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText(/This workspace has no active board yet/)).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('combobox', { name: /Add to board/ })).toBeInTheDocument();
  });

  it('re-reads the board and submits its whole arrangement plus the new item', async () => {
    await openAddToBoard();

    await chooseBoardAndAdd();

    await waitFor(() => expect(api.saves()).toHaveLength(1));
    const [save] = api.saves();
    expect(save.etag).toBe(`"board:${boardIds.board}:4"`);
    expect(save.body.items.map((item) => item.artifact_id)).toEqual([
      boardIds.chartArtifact,
      OTHER_CHART,
    ]);
    expect(await screen.findByRole('link', { name: 'Open it' })).toHaveAttribute(
      'href',
      `/boards/${boardIds.board}`
    );
  });

  it('reports a body the client refused as unsent, never as possibly committed', async () => {
    api.serveBoard(boardDetail([chartItem()], { title: '' }), boardDetail([chartItem()]));
    await openAddToBoard();
    await chooseBoardAndAdd();
    expect(
      await screen.findByText(
        'This arrangement is not one the server accepts, so nothing was sent.'
      )
    ).toBeInTheDocument();
    expect(api.saves()).toEqual([]);

    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));
    expect(await screen.findByRole('link', { name: 'Open it' })).toBeInTheDocument();
    expect(api.saves()).toHaveLength(1);
  });

  it.each([1, BOARD_ITEM_LIMIT - 1])(
    'sends the kept placement again after a lost response to a board of %i items',
    async (count) => {
      const before = chartItems(count);
      api.on('get', BOARD, () => {
        const [lost] = api.saves();
        if (!lost) return boardReply(boardDetail(before));
        const placed = chartItem({
          id: '10000000-0000-4000-8000-999999999999',
          item_key: lost.body.items[count].item_key,
          artifact_id: OTHER_CHART,
          position: count + 1,
        });
        return boardReply(boardDetail([...before, placed], { record_revision: 5 }));
      });
      api.on('put', BOARD, inTurn(new Response(null, { status: 502 }), boardReceipt()));
      await openAddToBoard();

      await chooseBoardAndAdd();
      expect(await screen.findByText(/The result could not be confirmed/)).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));

      expect(await screen.findByRole('link', { name: 'Open it' })).toHaveAttribute(
        'href',
        `/boards/${boardIds.board}`
      );
      const [first, retry] = api.saves();
      expect(api.saves()).toHaveLength(2);
      expect(retry).toEqual(first);
      expect(retry.path).toBe(`/api/boards/${boardIds.board}`);
      expect(retry.etag).toBe(`"board:${boardIds.board}:4"`);
      expect(retry.body.items.filter((item) => item.artifact_id === OTHER_CHART)).toHaveLength(1);
    }
  );

  it('re-reads the board under a new key once a retry is refused', async () => {
    api.on(
      'put',
      BOARD,
      inTurn(new Response(null, { status: 502 }), refusal(409, 'Conflict'), boardReceipt())
    );
    await openAddToBoard();

    await chooseBoardAndAdd();
    await screen.findByText(/The result could not be confirmed/);
    const add = screen.getByRole('button', { name: 'Add to board' });
    await userEvent.click(add);
    await waitFor(() => expect(api.saves()).toHaveLength(2));
    await waitFor(() => expect(add).toBeEnabled());
    expect(api.requestsTo('get', BOARD)).toHaveLength(1);

    await userEvent.click(add);
    await screen.findByRole('link', { name: 'Open it' });
    expect(api.requestsTo('get', BOARD)).toHaveLength(2);
    const [lost, refused, resent] = api.saves().map(({ key }) => key);
    expect(refused).toBe(lost);
    expect(resent).not.toBe(lost);
  });

  it('places nothing on a board already holding its limit', async () => {
    api.serveBoard(boardDetail(chartItems(BOARD_ITEM_LIMIT)));
    await openAddToBoard();

    await chooseBoardAndAdd();

    expect(
      await screen.findByText(
        `That board already holds the ${BOARD_ITEM_LIMIT} items a board may hold. Remove one there before placing this artifact.`
      )
    ).toBeInTheDocument();
    expect(api.saves()).toEqual([]);
  });

  it('says a workspace with no active board has nowhere to place the evidence', async () => {
    api.on('get', BOARDS, boardPage([]));
    await openAddToBoard();

    expect(await screen.findByText(/This workspace has no active board yet/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add to board' })).not.toBeInTheDocument();
  });
});

describe('picking a saved artifact', () => {
  async function openPicker(...replies: [Response | ArtifactPage, ...ArtifactPage[]]) {
    api.on('get', ARTIFACTS, inTurn(...replies));
    const onPlace = vi.fn();
    const user = userEvent.setup();
    const { queryClient } = await renderApp(
      <BoardAddItem items={[]} disabled={false} onPlace={onPlace} />
    );
    await user.click(screen.getByRole('button', { name: 'Add artifact' }));
    return { onPlace, user, queryClient };
  }

  it('shows a failed artifact read instead of an empty workspace and lists on retry', async () => {
    const { user } = await openPicker(unavailable(), page([artifactRead()]));
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText('No artifact has been saved in this workspace yet.')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: 'Add' })).toBeInTheDocument();
  });

  it('shows an unfamiliar artifact kind and makes Add unavailable', async () => {
    const artifact = artifactRead();
    Reflect.set(artifact, 'kind', '__proto__');

    const { onPlace, user } = await openPicker(page([artifact]));

    const add = await screen.findByRole('button', { name: 'Add' });
    expect(screen.getByText(/^Unknown artifact kind/)).toBeInTheDocument();
    expect(add).toBeDisabled();
    await user.click(add);
    expect(onPlace).not.toHaveBeenCalled();
  });

  it('refuses placement when the rendered Add control still shows a known kind', async () => {
    const { onPlace, user, queryClient } = await openPicker(page([artifactRead()]));
    const add = await screen.findByRole('button', { name: 'Add' });
    expect(add).toBeEnabled();
    const [[, listed]] = queryClient.getQueriesData<InfiniteData<ArtifactPage>>({});
    Reflect.set(listed!.pages[0].items[0], 'kind', 'model:v1');

    await user.click(add);

    expect(await screen.findByRole('alert')).toHaveTextContent('Unknown artifact kind');
    expect(onPlace).not.toHaveBeenCalled();
  });
});

describe('writing text in a cell', () => {
  const textKeys = () =>
    api.requestsTo('post', ARTIFACTS).map(({ headers }) => headers.get('Idempotency-Key'));

  const openCell = (items = [chartItem()]) =>
    renderApp(
      <BoardTextCell
        items={items.map(draftItem)}
        held={false}
        onComposed={vi.fn()}
        onDiscard={vi.fn()}
        onSaving={vi.fn()}
      />
    );

  async function write(text: string) {
    await openCell([]);
    await userEvent.type(screen.getByRole('textbox', { name: 'Text' }), text);
  }

  async function add() {
    await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));
    await screen.findByRole('button', { name: 'Add to board' });
  }

  it('returns keyboard focus to the picker on Escape and to the caret after insertion', async () => {
    await openCell();
    const user = userEvent.setup();
    const text = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Text' });
    const picker = screen.getByRole('combobox', { name: 'Insert citation' });
    await user.type(text, 'Ran higher.');
    await user.keyboard('{ArrowLeft}');
    await user.tab();
    expect(document.activeElement).toBe(picker);

    await user.keyboard('{Enter}');
    await screen.findByRole('option', { name: '1 · Synthetic titer' });
    await user.keyboard('{Escape}');

    await waitFor(() => expect(document.activeElement).toBe(picker));
    expect(text).toHaveValue('Ran higher.');

    await user.keyboard('{Enter}');
    const option = await screen.findByRole('option', { name: '1 · Synthetic titer' });
    await waitFor(() => expect(document.activeElement).toBe(option));
    await user.keyboard('{Enter}');

    await waitFor(() => expect(document.activeElement).toBe(text));
    expect(text).toHaveValue('Ran higher[](cite:1).');
    expect([text.selectionStart, text.selectionEnd]).toEqual([20, 20]);
  });

  describe('a text save whose answer was lost', () => {
    it.each([
      ['a server error', unavailable],
      ['a network error', () => Promise.reject(new TypeError('Failed to fetch'))],
    ])('after %s shows the failure and retries with the same key', async (_name, failure) => {
      api.on('post', ARTIFACTS, failure);
      await write('Treated ran higher.');

      await add();
      expect(await screen.findByText(/could not be confirmed/)).toBeInTheDocument();
      await add();

      expect(textKeys()).toHaveLength(2);
      expect(textKeys()[1]).toBe(textKeys()[0]);
    });

    it('sends changed text under a new key', async () => {
      api.on('post', ARTIFACTS, unavailable());
      await write('Treated ran higher.');

      await add();
      await userEvent.type(screen.getByRole('textbox', { name: 'Text' }), ' Again.');
      await add();

      expect(textKeys()).toHaveLength(2);
      expect(textKeys()[1]).not.toBe(textKeys()[0]);
    });
  });
});
