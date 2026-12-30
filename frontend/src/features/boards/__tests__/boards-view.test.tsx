import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { inTurn } from '@/__tests__/fetch-stub';
import {
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import BoardsView from '../boards-view';
import { BOARDS, sent, stubBoardApi } from './board-api-stub';

let api: ReturnType<typeof stubBoardApi>;
const reads = () => api.requestsTo('get', BOARDS);
const creates = () => api.requestsTo('post', BOARDS).map(sent);
const openList = (role: TestUser['role'] = 'technician') =>
  renderApp(<BoardsView />, { auth: { role }, url: '/boards' });

beforeEach(() => {
  api = stubBoardApi();
  api.on('get', BOARDS, boardPage([]));
});

describe('boards list', () => {
  it('offers a viewer no way to create a board', async () => {
    await openList('viewer');

    expect(await screen.findByText('No active boards.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New board' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Start from a template' })).not.toBeInTheDocument();
  });

  it('names the item count, the authorship and the template it came from', async () => {
    api.on(
      'get',
      BOARDS,
      boardPage([
        boardRead({
          item_count: 3,
          authorship: 'human',
          creator: {
            principal_id: '00000000-0000-0000-0000-000000000200',
            principal_type: 'user',
            actor_name: 'Developer',
            credential_kind: 'delegated',
          },
          template: { key: 'run-comparison:v2', version: 2, hash: 'c'.repeat(64), slot: null },
        }),
      ])
    );
    await openList();

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(within(row).getByText('3')).toBeInTheDocument();
    const draft = within(row).getByText('Drafted by an agent credential');
    expect(draft).toHaveAttribute(
      'title',
      "Drafted under an agent credential held by Developer. It stays a draft until a person has reviewed it; publishing or archiving it is that person's decision, never the agent's."
    );
    expect(
      await within(row).findByText('From Run comparison with interpretation')
    ).toBeInTheDocument();
    expect(within(row).queryByText(/run-comparison/)).not.toBeInTheDocument();
  });

  it('pages the server rather than filtering one loaded page', async () => {
    api.on(
      'get',
      BOARDS,
      inTurn(
        boardPage([boardRead()], 'cursor-2'),
        boardPage([boardRead({ id: '20000000-0000-4000-8000-000000000001', title: 'Second' })])
      )
    );
    await openList();

    await userEvent.click(await screen.findByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('Second')).toBeInTheDocument();
    expect(Object.fromEntries(reads().at(-1)?.query ?? [])).toMatchObject({
      cursor: 'cursor-2',
      state: 'active',
    });
  });

  it('creates an empty board and opens it', async () => {
    api.on('post', BOARDS, boardReceipt({ operation: 'boards.create', status_code: 201 }));
    const { router } = await openList();

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    await userEvent.type(screen.getByRole('textbox'), 'Aeration review');
    await userEvent.click(screen.getByRole('button', { name: 'Create board' }));

    await waitFor(() =>
      expect(creates()).toMatchObject([
        { body: { title: 'Aeration review', items: [] }, key: expect.stringMatching(/^ui-/) },
      ])
    );
    await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
    expect(router.history.length).toBe(2);
  });
});
