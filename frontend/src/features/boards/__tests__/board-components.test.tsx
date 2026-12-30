import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  boardDetail,
  boardIds,
  boardPage,
  boardRead,
  chartItem,
} from '@/__tests__/fixtures/board-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import { BOARD_ITEM_LIMIT } from '@/lib/validation/boards.schema';
import { AddToBoard } from '../components/add-to-board';
import { BoardTextCell } from '../components/board-text-cell';
import { draftItem } from '../lib/board-document';
import { ARTIFACTS, BOARDS, chartItems, stubBoardApi, unavailable } from './board-api-stub';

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
    it.each([['a server error', unavailable]])(
      'after %s shows the failure and retries with the same key',
      async (_name, failure) => {
        api.on('post', ARTIFACTS, failure);
        await write('Treated ran higher.');

        await add();
        expect(await screen.findByText(/could not be confirmed/)).toBeInTheDocument();
        await add();

        expect(textKeys()).toHaveLength(2);
        expect(textKeys()[1]).toBe(textKeys()[0]);
      }
    );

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
