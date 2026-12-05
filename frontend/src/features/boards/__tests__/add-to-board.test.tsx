import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardDetail,
  boardIds,
  boardPage,
  boardRead,
  boardReceipt,
  chartItem,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { chooseOption } from '@/__tests__/select-option';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { APIError, UnsentRequestError } from '@/lib/api/errors';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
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
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));

const update = vi.mocked(boardsAPI.update);
const renderWithProviders = (ui: ReactElement) =>
  renderAt('/', ui, { wrapper: testQueryWrapper() });
const OTHER_CHART = '30000000-0000-4000-8000-000000000001';

function submitted(): BoardDocument {
  return update.mock.calls[0][1];
}

beforeEach(() => {
  vi.clearAllMocks();
  update.mockResolvedValue(boardReceipt());
  vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
});

describe('adding saved evidence to an existing board', () => {
  it('shows a failed board list instead of an empty workspace and lists on retry', async () => {
    vi.mocked(boardsAPI.list)
      .mockRejectedValueOnce(new APIError(503, 'Unavailable'))
      .mockResolvedValue(boardPage([boardRead()]));
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByText(/This workspace has no active board yet/)).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('combobox', { name: /Add to board/ })).toBeInTheDocument();
  });

  it('re-reads the board and submits its whole arrangement plus the new item', async () => {
    vi.mocked(boardsAPI.list).mockResolvedValue(boardPage([boardRead()]));
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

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
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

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
      await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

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
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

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
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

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
    await renderWithProviders(<AddToBoard artifactId={OTHER_CHART} />);

    expect(await screen.findByText(/This workspace has no active board yet/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add to board' })).not.toBeInTheDocument();
  });
});
