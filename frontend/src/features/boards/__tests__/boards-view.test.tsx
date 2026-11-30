import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
  runComparisonTemplate,
} from '@/__tests__/fixtures/board-test-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { navigation } from '@/__tests__/navigation-mock';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { APIError } from '@/lib/api/errors';
import BoardsView from '../boards-view';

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
const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
    isSwitching: false,
  }),
}));
vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

const list = vi.mocked(boardsAPI.list);

beforeEach(() => {
  vi.clearAllMocks();
  session.role = 'technician';
  vi.mocked(templatesAPI.list).mockResolvedValue({
    schema_version: 1,
    templates: [runComparisonTemplate()],
  });
});

describe('boards list', () => {
  it('offers a viewer no way to create a board', async () => {
    session.role = 'viewer';
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);

    expect(await screen.findByText('No active boards.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New board' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Start from a template' })).not.toBeInTheDocument();
  });

  it('offers a technician both ways to create a board', async () => {
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);

    expect(await screen.findByRole('button', { name: 'New board' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Start from a template' })).toHaveAttribute(
      'href',
      '/templates'
    );
  });

  it('reports an empty workspace rather than an empty table', async () => {
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);

    await chooseOption(screen.getByRole('combobox', { name: 'State' }), 'Any state', userEvent);

    expect(
      await screen.findByText('No board has been created in this workspace yet.')
    ).toBeInTheDocument();
  });

  it('says no board is active rather than that none was ever created', async () => {
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);

    expect(await screen.findByText('No active boards.')).toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();
  });

  it('holds a skeleton while the first page is in flight', () => {
    list.mockReturnValue(new Promise(() => undefined));
    const { container } = renderWithProviders(<BoardsView />);
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('offers a retry when the list cannot be loaded', async () => {
    list.mockRejectedValue(new APIError(500, 'Server error'));
    renderWithProviders(<BoardsView />);
    expect(await screen.findByText(/Could not load boards/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();
  });

  it('says no board is archived rather than that none was ever created', async () => {
    list.mockResolvedValueOnce(boardPage([boardRead()]));
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);
    await screen.findByRole('link', { name: 'Strain review' });

    await chooseOption(screen.getByRole('combobox', { name: 'State' }), 'Archived', userEvent);

    expect(await screen.findByText('No archived boards.')).toBeInTheDocument();
    expect(
      screen.queryByText('No board has been created in this workspace yet.')
    ).not.toBeInTheDocument();
  });

  it('names the arrangement, the item count, the authorship and the template it came from', async () => {
    list.mockResolvedValue(
      boardPage([
        boardRead({
          mode: 'grid',
          item_count: 3,
          authorship: 'human',
          creator: {
            principal_id: '00000000-0000-0000-0000-000000000200',
            principal_type: 'user',
            actor_name: 'Developer',
            credential_kind: 'delegated',
          },
          template: { key: 'run-comparison:v1', version: 1, hash: 'c'.repeat(64), slot: null },
        }),
      ])
    );
    renderWithProviders(<BoardsView />);

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(within(row).getByText('Grid')).toBeInTheDocument();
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
    vi.mocked(templatesAPI.list).mockReturnValue(new Promise(() => undefined));
    list.mockResolvedValue(
      boardPage([
        boardRead({
          template: { key: 'run-comparison:v1', version: 1, hash: 'c'.repeat(64), slot: null },
        }),
      ])
    );
    renderWithProviders(<BoardsView />);

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    await waitFor(() => expect(templatesAPI.list).toHaveBeenCalled());
    expect(within(row).queryByText(/^From /)).not.toBeInTheDocument();
  });

  it('names a template missing from the catalogue without showing its key', async () => {
    list.mockResolvedValue(
      boardPage([
        boardRead({
          template: { key: 'retired-layout:v3', version: 3, hash: 'd'.repeat(64), slot: null },
        }),
      ])
    );
    renderWithProviders(<BoardsView />);

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(await within(row).findByText('From a starter template')).toBeInTheDocument();
    expect(within(row).queryByText(/retired-layout/)).not.toBeInTheDocument();
  });

  it('carries no handoff note on a board a person wrote', async () => {
    list.mockResolvedValue(boardPage([boardRead()]));
    renderWithProviders(<BoardsView />);

    const row = within(await screen.findByRole('table')).getAllByRole('row')[1];
    expect(within(row).getByText('Written by a person')).not.toHaveAttribute('title');
  });

  it('shows neutral labels for unfamiliar board state, mode and authorship', async () => {
    const board = boardRead();
    Reflect.set(board, 'state', 'pending');
    Reflect.set(board, 'mode', '__proto__');
    Reflect.set(board, 'authorship', 'constructor');
    list.mockResolvedValue(boardPage([board]));

    renderWithProviders(<BoardsView />);

    expect(await screen.findByText('Unknown mode')).toBeInTheDocument();
    expect(screen.getByText('Unknown status')).toBeInTheDocument();
    expect(screen.getByText('Authorship unknown')).toBeInTheDocument();
  });

  it('marks an archived board and keeps it reachable', async () => {
    list.mockResolvedValue(boardPage([boardRead({ state: 'archived' })]));
    renderWithProviders(<BoardsView />);

    const link = await screen.findByRole('link', { name: 'Strain review' });
    expect(link).toHaveAttribute('href', `/boards/${boardIds.board}`);
    const row = link.closest('tr');
    expect(within(row as HTMLElement).getByText('Archived')).toBeInTheDocument();
  });

  it('lists boards from a response carrying fields this client does not know', async () => {
    const actual = await vi.importActual<typeof import('@/lib/api/endpoints/boards')>(
      '@/lib/api/endpoints/boards'
    );
    list.mockImplementation(actual.boardsAPI.list);
    const board = boardRead();
    const body = {
      schema_version: 1,
      items: [{ ...board, pinned: true, creator: { ...board.creator, avatar_url: null } }],
      next_cursor: null,
      total: 1,
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(body)))
    );
    onTestFinished(() => {
      vi.unstubAllGlobals();
    });
    renderWithProviders(<BoardsView />);

    const link = await screen.findByRole('link', { name: 'Strain review' });
    expect(link).toHaveAttribute('href', `/boards/${boardIds.board}`);
    const row = within(link.closest('tr') as HTMLElement);
    expect(row.getByText('Written by a person')).toBeInTheDocument();
  });

  it('pages the server rather than filtering one loaded page', async () => {
    list.mockResolvedValueOnce(boardPage([boardRead()], 'cursor-2'));
    list.mockResolvedValueOnce(
      boardPage([boardRead({ id: '20000000-0000-4000-8000-000000000001', title: 'Second' })])
    );
    renderWithProviders(<BoardsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('Second')).toBeInTheDocument();
    expect(list).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: 'cursor-2', state: 'active' }),
      expect.anything()
    );
  });

  it('creates an empty board and opens it', async () => {
    list.mockResolvedValue(boardPage([]));
    vi.mocked(boardsAPI.create).mockResolvedValue(
      boardReceipt({ operation: 'boards.create', status_code: 201 })
    );
    renderWithProviders(<BoardsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    await userEvent.type(screen.getByRole('textbox'), 'Aeration review');
    await userEvent.click(screen.getByRole('button', { name: 'Create board' }));

    await waitFor(() =>
      expect(boardsAPI.create).toHaveBeenCalledWith(
        { title: 'Aeration review', mode: 'document', items: [] },
        expect.stringMatching(/^ui-/)
      )
    );
    expect(navigation.push).toHaveBeenCalledWith(`/boards/${boardIds.board}`);
  });

  it('keeps Create closed when the committed receipt has an unfamiliar result kind', async () => {
    list.mockResolvedValue(boardPage([]));
    const receipt = boardReceipt();
    Reflect.set(receipt.result, 'kind', 'scheduled_board');
    vi.mocked(boardsAPI.create).mockResolvedValue(receipt);
    renderWithProviders(<BoardsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    await userEvent.type(screen.getByRole('textbox'), 'Aeration review');
    const create = screen.getByRole('button', { name: 'Create board' });
    await userEvent.click(create);

    expect(
      await screen.findByText('Board created. The board link is unavailable.')
    ).toBeInTheDocument();
    expect(create).toBeDisabled();
    await userEvent.click(create);
    expect(boardsAPI.create).toHaveBeenCalledTimes(1);
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('refuses to create a board with no title without sending a request', async () => {
    list.mockResolvedValue(boardPage([]));
    renderWithProviders(<BoardsView />);

    await userEvent.click(await screen.findByRole('button', { name: 'New board' }));
    expect(screen.getByRole('button', { name: 'Create board' })).toBeDisabled();
    expect(boardsAPI.create).not.toHaveBeenCalled();
  });
});

it('keeps the service API-key label distinct from a delegated human draft', async () => {
  list.mockResolvedValue(
    boardPage([
      boardRead({
        authorship: 'agent',
        creator: {
          principal_id: boardIds.principal,
          principal_type: 'service',
          actor_name: 'Bench agent',
          credential_kind: 'api_key',
        },
      }),
    ])
  );
  renderWithProviders(<BoardsView />);
  expect(await screen.findByText('Written by an agent')).not.toHaveAttribute('title');
  expect(screen.queryByText('Drafted by an agent credential')).toBeNull();
});
