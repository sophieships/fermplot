import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import {
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
} from '@/__tests__/fixtures/board-test-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import { pending, sent } from '@/features/artifacts/__tests__/artifact-api-stub';
import BoardsView from '../boards-view';
import { BOARDS, stubBoardApi, TEMPLATES } from './board-api-stub';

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

  it('offers a technician both ways to create a board', async () => {
    await openList();

    expect(await screen.findByRole('button', { name: 'New board' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Start from a template' })).toHaveAttribute(
      'href',
      '/templates'
    );
  });

  it('reports an empty workspace rather than an empty table', async () => {
    await openList();

    await chooseOption(screen.getByRole('combobox', { name: 'State' }), 'Any state', userEvent);

    expect(
      await screen.findByText('No board has been created in this workspace yet.')
    ).toBeInTheDocument();
  });

  it('says no board is active rather than that none was ever created', async () => {
    await openList();

    expect(await screen.findByText('No active boards.')).toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();
  });

  it('holds a skeleton while the first page is in flight', async () => {
    api.on('get', BOARDS, pending());
    const { container } = await openList();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('offers a retry when the list cannot be loaded', async () => {
    api.on('get', BOARDS, new Response(null, { status: 500 }));
    await openList();
    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();

    const calls = reads().length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(reads().length).toBeGreaterThan(calls));
  });

  it('says no board is archived rather than that none was ever created', async () => {
    api.on('get', BOARDS, inTurn(boardPage([boardRead()]), boardPage([])));
    await openList();
    await screen.findByRole('link', { name: 'Strain review' });

    await chooseOption(screen.getByRole('combobox', { name: 'State' }), 'Archived', userEvent);

    expect(await screen.findByText('No archived boards.')).toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();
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

  it('shows no template badge until the catalogue has loaded', async () => {
    api.on('get', TEMPLATES, pending());
    api.on(
      'get',
      BOARDS,
      boardPage([
        boardRead({
          template: { key: 'run-comparison:v2', version: 2, hash: 'c'.repeat(64), slot: null },
        }),
      ])
    );
    await openList();

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    await waitFor(() => expect(api.requestsTo('get', TEMPLATES)).toHaveLength(1));
    expect(within(row).queryByText(/^From /)).not.toBeInTheDocument();
  });

  it('names a template missing from the catalogue without showing its key', async () => {
    api.on(
      'get',
      BOARDS,
      boardPage([
        boardRead({
          template: { key: 'retired-layout:v3', version: 3, hash: 'd'.repeat(64), slot: null },
        }),
      ])
    );
    await openList();

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(await within(row).findByText('From a starter template')).toBeInTheDocument();
    expect(within(row).queryByText(/retired-layout/)).not.toBeInTheDocument();
  });

  it('carries no handoff note on a board a person wrote', async () => {
    api.on('get', BOARDS, boardPage([boardRead()]));
    await openList();

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(within(row).getByText('Written by a person')).not.toHaveAttribute('title');
  });

  it('shows neutral labels for unfamiliar board state and authorship', async () => {
    const board = boardRead();
    Reflect.set(board, 'state', 'pending');
    Reflect.set(board, 'authorship', 'constructor');
    api.on('get', BOARDS, boardPage([board]));

    await openList();

    expect(await screen.findByText('Unknown status')).toBeInTheDocument();
    expect(screen.getByText('Authorship unknown')).toBeInTheDocument();
  });

  it('marks an archived board and keeps it reachable', async () => {
    api.on('get', BOARDS, boardPage([boardRead({ state: 'archived' })]));
    await openList();

    const link = await screen.findByRole('link', { name: 'Strain review' });
    expect(link).toHaveAttribute('href', `/boards/${boardIds.board}`);
    const row = link.closest('tr');
    expect(within(row as HTMLElement).getByText('Archived')).toBeInTheDocument();
  });

  it('lists boards from a response carrying fields this client does not know', async () => {
    const board = boardRead();
    const body = {
      schema_version: 1,
      items: [{ ...board, pinned: true, creator: { ...board.creator, avatar_url: null } }],
      next_cursor: null,
      total: 1,
    };
    api.on('get', BOARDS, jsonResponse(body));
    await openList();

    const link = await screen.findByRole('link', { name: 'Strain review' });
    expect(link).toHaveAttribute('href', `/boards/${boardIds.board}`);
    const row = within(link.closest('tr') as HTMLElement);
    expect(row.getByText('Written by a person')).toBeInTheDocument();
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

  it.each([
    ['rate limiting', new Response(null, { status: 429 }), /Too many requests/],
    ['contention', refusal(409, { code: 'command_busy' }), /Another command is still running/],
  ] as const)(
    'recovers a lost board receipt through %s',
    async (_reason, interruption, message) => {
      api.on(
        'post',
        BOARDS,
        inTurn(
          () => Promise.reject(new TypeError('Lost response')),
          interruption,
          boardReceipt({ operation: 'boards.create', status_code: 201 })
        )
      );
      const { router } = await openList();
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: 'New board' }));
      await user.type(screen.getByRole('textbox'), 'Shared review');
      const submit = screen.getByRole('button', { name: 'Create board' });
      await user.click(submit);
      await screen.findByText(/Retry to recover the same command/);
      await waitFor(() => expect(submit).toBeEnabled());
      await user.click(submit);
      await screen.findByText(message);
      await waitFor(() => expect(submit).toBeEnabled());
      await user.click(submit);
      await waitFor(() => expect(router.state.location.href).toBe(`/boards/${boardIds.board}`));
      const [first] = creates();
      expect(creates()).toEqual([first, first, first]);
    }
  );

  it('keeps Create closed when the committed receipt has an unfamiliar result kind', async () => {
    const receipt = boardReceipt();
    Reflect.set(receipt.result, 'kind', 'scheduled_board');
    api.on('post', BOARDS, receipt);
    const { router } = await openList();

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    await userEvent.type(screen.getByRole('textbox'), 'Aeration review');
    const create = screen.getByRole('button', { name: 'Create board' });
    await userEvent.click(create);

    expect(
      await screen.findByText('Board created. The board link is unavailable.')
    ).toBeInTheDocument();
    expect(create).toBeDisabled();
    await userEvent.click(create);
    expect(creates()).toHaveLength(1);
    expect(router.state.location.href).toBe('/boards');
  });

  it('refuses to create a board with no title without sending a request', async () => {
    await openList();

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    expect(screen.getByRole('button', { name: 'Create board' })).toBeDisabled();
    expect(creates()).toEqual([]);
  });
});
