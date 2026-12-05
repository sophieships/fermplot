import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  narrativeMaterialization,
  runComparisonTemplate,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { APIError } from '@/lib/api/errors';
import BoardEditorView from '../board-editor-view';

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
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => true,
    can: () => true,
    isLoading: false,
    error: null,
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

const get = vi.mocked(boardsAPI.get);
const renderWithProviders = (ui: ReactElement) =>
  renderAt('/', ui, { wrapper: testQueryWrapper() });

beforeEach(() => {
  vi.clearAllMocks();
  get.mockResolvedValue(versionedBoard());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
    id === boardIds.narrative ? narrativeMaterialization() : chartMaterialization()
  );
  vi.mocked(templatesAPI.list).mockResolvedValue({
    schema_version: 1,
    templates: [runComparisonTemplate()],
  });
});

async function open() {
  await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
}

describe('board editor load errors', () => {
  it('says a foreign or absent board is not visible without echoing the id', async () => {
    get.mockRejectedValue(new APIError(404, 'Not Found', { detail: { code: 'not_found' } }));
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const alert = await screen.findByText('This board is not visible in this workspace.');
    expect(alert).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(boardIds.board))).not.toBeInTheDocument();
  });

  it('shows a failed board read and loads the board on retry', async () => {
    get.mockRejectedValueOnce(new APIError(503, 'Service Unavailable'));
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(
      await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' })
    ).toBeInTheDocument();
  });

  it('reports an unavailable item’s evidence rather than drawing nothing', async () => {
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    vi.mocked(artifactsAPI.materialization).mockRejectedValue(new APIError(404, 'Not Found'));
    await open();
    expect(
      await screen.findByText(
        'The evidence this item shows is no longer visible in this workspace.'
      )
    ).toBeInTheDocument();
  });

  it('shows a failed evidence read and draws the item on retry', async () => {
    get.mockResolvedValue(versionedBoard(boardDetail([chartItem()])));
    vi.mocked(artifactsAPI.materialization).mockRejectedValueOnce(
      new APIError(503, 'Service Unavailable')
    );
    await open();
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.queryByText('The server is unavailable. Try again shortly.')).toBeNull();
  });
});
