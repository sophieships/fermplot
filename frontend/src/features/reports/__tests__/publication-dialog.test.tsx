import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactDependency, versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardIds,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { PublicationDialog } from '@/features/boards/components/publication-dialog';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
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
async function renderDialog() {
  await renderWithProviders(
    <PublicationDialog boardId={boardIds.board} title="Strain review" disabled={false} />
  );
}
async function openReview() {
  await renderDialog();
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
    expect(visibleText(dialog)).not.toMatch(/frozen|edition|grid spans|coherent|renderer/i);
  });

  it('needs one confirmation and submits the reviewed board ETag and exact pins', async () => {
    const user = await openReview();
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
        title: 'Strain review',
        mode: 'document',
        items: [
          {
            item_key: 'comparison',
            artifact_id: boardIds.chartArtifact,
            version_id: boardIds.chartVersion,
            materialization_id: boardIds.chart,
            caption: 'Treatment against control.',
            layout: { width: 'full', page_break_before: false },
            citations: [],
          },
          {
            item_key: 'narrative',
            artifact_id: boardIds.narrativeArtifact,
            version_id: boardIds.narrativeVersion,
            materialization_id: boardIds.narrative,
            caption: null,
            layout: { width: 'full', page_break_before: false },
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

  it.each(['api_key', 'delegated'] as const)(
    'shows the exact reviewed narrative author for %s',
    async (credential) => {
      const reviewed = versionRead({
        id: boardIds.narrativeVersion,
        artifact_id: boardIds.narrativeArtifact,
      });
      reviewed.author = {
        ...reviewed.author,
        actor_name: 'Analysis Assistant',
        principal_type: credential === 'delegated' ? 'user' : 'service',
        credential_kind: credential,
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
        credential === 'delegated' ? 'Drafted by an agent credential' : 'Written by an agent'
      );
      expect(artifactsAPI.versions).toHaveBeenLastCalledWith(
        boardIds.narrativeArtifact,
        { cursor: 'older-page' },
        { signal: expect.any(AbortSignal) }
      );
    }
  );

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

  it('blocks a board that holds more data than a report can hold', async () => {
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id) =>
      id === boardIds.chart
        ? chartMaterialization({ payload_bytes: 17 * 1024 * 1024 })
        : narrativeMaterialization()
    );
    await openReview();
    for (const said of screen.getAllByText(
      'These items hold 17 MiB of data; a published report holds 16 MiB. Remove an item before publishing.'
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

  it('reloads changed inputs and asks for the confirmation again', async () => {
    vi.mocked(reportsAPI.publish).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'publication_inputs_changed',
          item_key: 'comparison',
          reasons: ['run_changed'],
        },
      })
    );
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Reload the board and review every item again'
    );
    expect(screen.getByText('The board changed. Reload it to continue.')).toBeVisible();
    expect(publishButton()).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Reload' }));
    await waitFor(() => expect(boardsAPI.get).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('checkbox', { name: /I have reviewed/ })).not.toBeChecked();
    expect(publishButton()).toBeDisabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('replays the same idempotency key after an unconfirmed response', async () => {
    vi.mocked(reportsAPI.publish)
      .mockRejectedValueOnce(new NetworkError('Lost response'))
      .mockRejectedValueOnce(new APIError(409, 'Busy', { detail: { code: 'command_busy' } }));
    const user = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry to recover the same command');
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Another command is still running');
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    const calls = vi.mocked(reportsAPI.publish).mock.calls;
    expect(calls[1][2]).toBe(calls[0][2]);
    expect(calls[2][2]).toBe(calls[0][2]);
    expect(calls[1][3]).toBe(`"board:${boardIds.board}:4"`);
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
