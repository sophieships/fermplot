import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactDependency, versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  kpiItem,
  kpiMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { PublicationDialog } from '@/features/boards/components/publication-dialog';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { APIError, NetworkError } from '@/lib/api/errors';
import { publishReceipt } from './report-test-fixtures';

vi.mock(
  '@/lib/api/endpoints/boards',
  () =>
    ({ boardsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/boards')
    >
);
vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { materialization: vi.fn(), versions: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock(
  '@/lib/api/endpoints/reports',
  () =>
    ({ reportsAPI: { publish: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/reports')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace', isSwitching: false }),
}));
const caps = vi.hoisted(() => ({
  enabled: true,
  can: true,
  loading: false,
  error: null as Error | null,
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => caps.enabled,
    can: () => caps.can,
    isLoading: caps.loading,
    error: caps.error,
  }),
}));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div>Chart</div>,
}));

beforeEach(() => {
  vi.clearAllMocks();
  caps.enabled = true;
  caps.can = true;
  caps.loading = false;
  caps.error = null;
  vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard());
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
    id === boardIds.chart ? chartMaterialization() : narrativeMaterialization()
  );
  vi.mocked(artifactsAPI.versions).mockResolvedValue({
    schema_version: 1,
    items: [
      versionRead({ id: boardIds.narrativeVersion, artifact_id: boardIds.narrativeArtifact }),
    ],
    next_cursor: null,
  });
  vi.mocked(reportsAPI.publish).mockResolvedValue(publishReceipt());
});
async function renderDialog(client = createTestQueryClient()) {
  await renderAt(
    '/',
    <PublicationDialog boardId={boardIds.board} title="Strain review" disabled={false} />,
    { wrapper: testQueryWrapper(client) }
  );
}
async function openReview(client = createTestQueryClient()) {
  await renderDialog(client);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Publish' }));
  await screen.findByRole('listitem', { name: 'Synthetic titer' });
  return user;
}
function publishButton() {
  return within(screen.getByRole('dialog')).getByRole('button', { name: 'Publish' });
}
function visibleText(dialog: HTMLElement) {
  const copy = dialog.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('details').forEach((group) => group.remove());
  return copy.textContent ?? '';
}
async function confirm(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('checkbox', { name: /I have reviewed/ }));
}

describe('publication dialog', () => {
  it('says what publishing does and lists the items by title with a status in words', async () => {
    await openReview();
    const dialog = screen.getByRole('dialog', { name: 'Publish Strain review' });
    expect(dialog).toHaveTextContent(
      'Publishing saves a fixed copy to Reports. The copy cannot be edited; this board stays editable.'
    );
    const items = Array.from(within(dialog).getAllByRole('list')[0].children);
    expect(items.map((item) => item.getAttribute('aria-label'))).toEqual([
      'Synthetic titer',
      'Interpretation',
    ]);
    for (const item of items) expect(item).toHaveTextContent('Ready to publish');
    expect(visibleText(dialog)).not.toMatch(/frozen|edition|coherent|renderer/i);
  });

  it('needs one confirmation and submits the reviewed board ETag and exact pins', async () => {
    const board = versionedBoard();
    board.data.board.title = 'Reviewed title';
    vi.mocked(boardsAPI.get).mockResolvedValueOnce(board);
    const user = await openReview();
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Publish Reviewed title');
    expect(publishButton()).toBeDisabled();
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    await confirm(user);
    expect(publishButton()).toBeEnabled();
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    expect(screen.getByRole('status')).not.toHaveTextContent(/[0-9a-f]{8}-[0-9a-f]{4}-/);
    expect(reportsAPI.publish).toHaveBeenCalledWith(
      boardIds.board,
      {
        title: 'Reviewed title',
        items: [
          {
            item_key: 'comparison',
            artifact_id: boardIds.chartArtifact,
            version_id: boardIds.chartVersion,
            materialization_id: boardIds.chart,
            caption: 'Treatment against control.',
            citations: [],
          },
          {
            item_key: 'narrative',
            artifact_id: boardIds.narrativeArtifact,
            version_id: boardIds.narrativeVersion,
            materialization_id: boardIds.narrative,
            caption: null,
            citations: [{ evidence_item_key: 'comparison', materialization_id: boardIds.chart }],
          },
        ],
        acknowledgements: {
          narrative: true,
          sources_and_quality: true,
          warnings: true,
          pins: true,
        },
      },
      expect.stringMatching(/^ui-/),
      `"board:${boardIds.board}:4"`
    );
  });

  it('keeps every replacement open until the new pins are confirmed', async () => {
    const client = createTestQueryClient();
    const chart = chartItem({ materialization_id: boardIds.refreshedChart });
    const kpi = kpiItem({ position: 2 });
    const nextKpi = { ...kpi, materialization_id: boardIds.rewrittenNarrative };
    vi.mocked(boardsAPI.get)
      .mockResolvedValueOnce(versionedBoard(boardDetail([chartItem(), kpi])))
      .mockResolvedValueOnce(versionedBoard(boardDetail([chart, kpi])))
      .mockResolvedValue(versionedBoard(boardDetail([chart, nextKpi])));
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === kpi.materialization_id || id === nextKpi.materialization_id
        ? { ...kpiMaterialization(), id }
        : chartMaterialization({ id })
    );
    const user = await openReview(client);
    await confirm(user);
    await act(() => client.refetchQueries());
    await waitFor(() => expect(screen.getByRole('checkbox')).not.toBeChecked());
    await act(() => client.refetchQueries());

    await waitFor(() => expect(screen.getAllByText('Preview updated evidence')).toHaveLength(2));
    expect(publishButton()).toBeDisabled();
    expect(screen.getByRole('heading', { name: /Synthetic artifact titer/ })).toBeVisible();
    await confirm(user);
    expect(screen.getAllByText('Preview')).toHaveLength(2);
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    const request = vi.mocked(reportsAPI.publish).mock.calls[0][1];
    expect(request.items.map((item) => item.materialization_id)).toEqual([
      boardIds.refreshedChart,
      boardIds.rewrittenNarrative,
    ]);
  });

  it('keeps consent when a refetch resolves the same fixed pin', async () => {
    const client = createTestQueryClient();
    const fixed = chartItem({ binding: 'pinned', pinned_version_id: boardIds.chartVersion });
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([fixed])));
    const user = await openReview(client);
    await confirm(user);
    await act(() => client.refetchQueries());

    expect(await screen.findByRole('checkbox')).toBeChecked();
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    expect(vi.mocked(reportsAPI.publish).mock.calls[0][1].items[0].materialization_id).toBe(
      boardIds.chart
    );
  });

  it('shows the exact reviewed narrative author under delegation', async () => {
    const reviewed = versionRead({
      id: boardIds.narrativeVersion,
      artifact_id: boardIds.narrativeArtifact,
    });
    reviewed.author = {
      ...reviewed.author,
      actor_name: 'Analysis Assistant',
      principal_type: 'user',
      credential_kind: 'delegated',
    };
    vi.mocked(artifactsAPI.versions)
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [versionRead()],
        next_cursor: 'older-page',
      })
      .mockResolvedValueOnce({ schema_version: 1, items: [reviewed], next_cursor: null });
    await openReview();
    expect(screen.getByText(/^Analysis Assistant/)).toHaveTextContent(
      'Drafted by an agent credential'
    );
    expect(artifactsAPI.versions).toHaveBeenLastCalledWith(
      boardIds.narrativeArtifact,
      { cursor: 'older-page' },
      { signal: expect.any(AbortSignal) }
    );
  });

  it('withholds the confirmation and says why when the narrative version cannot be found', async () => {
    vi.mocked(artifactsAPI.versions).mockResolvedValue({
      schema_version: 1,
      items: [versionRead()],
      next_cursor: null,
    });
    await renderDialog();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The reviewed narrative version is unavailable.'
    );
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
  });

  it('names the item whose saved evidence cannot be read', async () => {
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) => {
      if (id === boardIds.chart) throw new APIError(404, 'Not Found');
      return narrativeMaterialization();
    });
    await renderDialog();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The saved evidence of Synthetic titer is unavailable.'
    );
    expect(publishButton()).toBeDisabled();
  });

  it('says the board could not be loaded when the board request fails', async () => {
    vi.mocked(boardsAPI.get).mockRejectedValue(new APIError(503, 'Unavailable'));
    await renderDialog();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The server is unavailable. Try again shortly.'
    );
    expect(publishButton()).toBeDisabled();

    const calls = vi.mocked(boardsAPI.get).mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(vi.mocked(boardsAPI.get).mock.calls.length).toBeGreaterThan(calls));
  });

  it('names blocking problems in plain words, withholds the confirmation and gives the reason', async () => {
    const chart = chartMaterialization();
    chart.freshness = {
      ...chart.freshness,
      data_state: 'stale',
      definition_state: 'older_version',
      reasons: ['run_changed'],
    };
    chart.input_manifest.dependencies = [
      artifactDependency({
        edge_kind: 'run',
        run_id: boardIds.board,
        data_revision: 1,
        catalogue_epoch: 1,
      }),
      artifactDependency({
        edge_kind: 'data_source',
        data_source_id: boardIds.chartArtifact,
        source_sha256: null,
      }),
    ];
    const narrative = narrativeMaterialization();
    narrative.input_manifest.dependencies = [
      artifactDependency({
        edge_kind: 'run',
        run_id: boardIds.board,
        data_revision: 2,
        catalogue_epoch: 1,
      }),
    ];
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart ? chart : narrative
    );
    await openReview();
    const chartItem = screen.getByRole('listitem', { name: 'Synthetic titer' });
    expect(chartItem).toHaveTextContent('Blocks publishing');
    expect(chartItem).toHaveTextContent(
      'Data has changed since this item was saved: a consumed run changed.'
    );
    expect(chartItem).toHaveTextContent('This item was saved from an older definition.');
    expect(chartItem).toHaveTextContent('1 source file has no checksum');
    expect(
      screen.getAllByText('Uses a different revision of a run than another item on this board.')
    ).toHaveLength(2);
    expect(screen.getByText('4 problems block publishing.')).toBeVisible();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
    expect(visibleText(screen.getByRole('dialog'))).not.toMatch(/stale|older_version|run_changed/);
  });

  it('blocks an older citation and names the rebind the server asks for', async () => {
    const board = versionedBoard();
    board.data.items[1].citations[0].state = 'older';
    vi.mocked(boardsAPI.get).mockResolvedValue(board);
    await openReview();
    expect(screen.getByRole('listitem', { name: 'Interpretation' })).toHaveTextContent(
      'Blocks publishing'
    );
    expect(
      screen.getByText(
        'Cites an older version of Synthetic titer. Rebind the citations on the board before publishing.'
      )
    ).toBeInTheDocument();
    expect(screen.getByText('1 problem blocks publishing.')).toBeVisible();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
  });

  it('blocks a narrative whose saved text cites other evidence than the board', async () => {
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart
        ? chartMaterialization()
        : narrativeMaterialization(boardIds.refreshedChart)
    );
    await openReview();
    expect(
      screen.getByText(
        'The saved text cites other evidence than this board records. Rebind the citations on the board before publishing.'
      )
    ).toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
  });

  it('blocks an item with no data to show', async () => {
    const chart = chartMaterialization();
    chart.payload = { ...chart.payload, series: [], retained_point_count: 0 };
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart ? chart : narrativeMaterialization()
    );
    await openReview();
    expect(screen.getByRole('listitem', { name: 'Synthetic titer' })).toHaveTextContent(
      'This item has no data to show.'
    );
    expect(publishButton()).toBeDisabled();
  });

  it.each([
    [17 * 1024 * 1024, '17 MiB of data; a published report holds 16 MiB'],
    [16 * 1024 * 1024 + 1, '16,777,217 bytes of data; a published report holds 16,777,216 bytes'],
  ])('blocks a board whose %i bytes exceed what a report can hold', async (bytes, sizes) => {
    const narrative = narrativeMaterialization();
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart
        ? chartMaterialization({ payload_bytes: bytes - narrative.payload_bytes })
        : narrative
    );
    await openReview();
    for (const said of screen.getAllByText(
      `These items hold ${sizes}. Remove an item before publishing.`
    ))
      expect(said).toBeVisible();
    expect(publishButton()).toBeDisabled();
  });

  it('summarises the source files of an item outside the collapsed sections', async () => {
    const chart = chartMaterialization();
    chart.input_manifest.dependencies = [
      artifactDependency({
        edge_kind: 'data_source',
        data_source_id: boardIds.chartArtifact,
        source_sha256: 'a'.repeat(64),
      }),
      artifactDependency({
        edge_kind: 'data_source',
        data_source_id: boardIds.narrativeArtifact,
        source_sha256: 'b'.repeat(64),
      }),
    ];
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart ? chart : narrativeMaterialization()
    );
    await openReview();
    expect(visibleText(screen.getByRole('dialog'))).toContain(
      '2 source files, all with verified checksums.'
    );
  });

  it('lists captured warnings without blocking', async () => {
    const chart = chartMaterialization();
    chart.warnings = [
      { code: 'quality_exclusions', message: 'Bad observations excluded.', detail: {} },
    ];
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart ? chart : narrativeMaterialization()
    );
    const user = await openReview();
    expect(screen.getByRole('listitem', { name: 'Synthetic titer' })).toHaveTextContent(
      'Check before publishing'
    );
    expect(screen.getByText('Bad observations excluded.')).toBeInTheDocument();
    await confirm(user);
    expect(publishButton()).toBeEnabled();
  });

  it('says why a viewer cannot publish', async () => {
    caps.can = false;
    await openReview();
    expect(
      screen.getByText('You do not have permission to publish in this workspace.')
    ).toBeVisible();
    expect(publishButton()).toBeDisabled();
  });

  it.each([
    [409, 'publication_inputs_changed', 'Reload the board and review every item again'],
    [409, 'publication_definition_not_current', 'saved from an older definition'],
    [412, 'precondition_failed', 'This board changed since it was reviewed'],
  ])('requires a new review after %s %s', async (status, code, message) => {
    vi.mocked(reportsAPI.publish).mockRejectedValueOnce(
      new APIError(status, 'Refused', { detail: { code } })
    );
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByText('The board changed. Reload it to continue.')).toBeVisible();
    expect(publishButton()).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Reload' }));
    await waitFor(() => expect(boardsAPI.get).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('checkbox', { name: /I have reviewed/ })).not.toBeChecked();
    expect(publishButton()).toBeDisabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('retries the original publication after reopening on a newer board', async () => {
    vi.mocked(reportsAPI.publish)
      .mockRejectedValueOnce(new NetworkError('Lost response'))
      .mockRejectedValueOnce(new APIError(409, 'Busy', { detail: { code: 'command_busy' } }))
      .mockRejectedValueOnce(
        new APIError(429, 'Too Many Requests', { detail: 'Rate limit exceeded', limit: '5/minute' })
      );
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry to recover the same command');
    await user.keyboard('{Escape}');
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail([chartItem({ caption: 'Updated caption.' })], { record_revision: 5 })
      )
    );
    await user.click(screen.getByRole('button', { name: 'Publish' }));
    await screen.findByText('Updated caption.');
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Another command is still running');
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many requests. Try again shortly.'
    );
    expect(screen.getByRole('checkbox')).toHaveAccessibleName(/original submission/);
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    const calls = vi.mocked(reportsAPI.publish).mock.calls;
    expect(calls[1]).toEqual(calls[0]);
    expect(calls[2]).toEqual(calls[0]);
    expect(calls[3]).toEqual(calls[0]);
  });

  it.each([
    [409, 'publication_item_empty', 'no retained points'],
    [403, 'human_publisher_required', 'Only a person using their own scientist session'],
    [503, 'capability_unavailable', 'Reports are not available in this workspace'],
  ])('shows %s %s as a refusal in the dialog', async (status, code, words) => {
    vi.mocked(reportsAPI.publish).mockRejectedValue(
      new APIError(status, 'Refused', { detail: { code } })
    );
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(words);
    expect(
      screen.queryByRole('link', { name: 'Open the published report' })
    ).not.toBeInTheDocument();
  });

  it('keeps the completed review closed for an unfamiliar receipt kind', async () => {
    const receipt = publishReceipt();
    Reflect.set(receipt.result, 'kind', 'scheduled_publication');
    vi.mocked(reportsAPI.publish).mockResolvedValue(receipt);
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());

    expect(await screen.findByText('The report link is unavailable.')).toBeInTheDocument();
    expect(
      within(screen.getByRole('dialog')).queryByRole('button', { name: 'Publish' })
    ).toBeNull();
  });

  it('starts a new review after closing a published receipt', async () => {
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('checkbox', { name: /I have reviewed/ })).not.toBeChecked();
    expect(publishButton()).toBeDisabled();
    expect(
      screen.queryByRole('link', { name: 'Open the published report' })
    ).not.toBeInTheDocument();
  });

  it('opens from the keyboard, reaches the confirmation and restores focus on Escape', async () => {
    await renderDialog();
    const user = userEvent.setup();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Publish' })).toHaveFocus();
    await user.keyboard('{Enter}');
    const checkbox = await screen.findByRole('checkbox', { name: /I have reviewed/ });
    for (let index = 0; index < 12 && document.activeElement !== checkbox; index++)
      await user.tab();
    expect(checkbox).toHaveFocus();
    await user.keyboard(' ');
    expect(checkbox).toBeChecked();
    expect(publishButton()).toBeEnabled();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish' })).toHaveFocus();
  });
});
