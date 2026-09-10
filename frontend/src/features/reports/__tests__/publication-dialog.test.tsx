import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { ArtifactDependencyReadSchema } from '@/lib/validation/artifacts.schema';
import { APIError, NetworkError } from '@/lib/api/errors';
import {
  boardIds,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/features/boards/__tests__/board-test-fixtures';
import { versionRead } from '@/features/artifacts/__tests__/artifact-test-fixtures';
import { PublicationDialog } from '../components/publication-dialog';
import { publishReceipt } from './report-test-fixtures';

vi.mock('@/lib/api/endpoints/boards', () => ({ boardsAPI: { get: vi.fn() } }));
vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: { materialization: vi.fn(), versions: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/reports', () => ({ reportsAPI: { publish: vi.fn() } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace', isSwitching: false }),
}));
const caps = vi.hoisted(() => ({ enabled: true, loading: false, error: null as Error | null }));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => caps.enabled,
    can: () => caps.enabled,
    isLoading: caps.loading,
    error: caps.error,
  }),
}));
vi.mock('next/dynamic', () => ({ default: () => () => <div>Chart</div> }));

beforeEach(() => {
  vi.clearAllMocks();
  caps.enabled = true;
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
async function openReview() {
  renderWithProviders(<PublicationDialog boardId={boardIds.board} disabled={false} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Publish' }));
  await screen.findByRole('checkbox', { name: /exact versions/ });
  return user;
}
async function acknowledge(user: ReturnType<typeof userEvent.setup>) {
  for (const checkbox of screen.getAllByRole('checkbox')) await user.click(checkbox);
}

describe('publication review', () => {
  it('requires four separate acknowledgments and submits the reviewed board ETag and exact pins', async () => {
    const user = await openReview();
    const publish = screen.getByRole('button', { name: 'Publish edition' });
    expect(publish).toBeDisabled();
    const checkboxes = screen.getAllByRole('checkbox');
    expect(checkboxes).toHaveLength(4);
    for (const checkbox of checkboxes.slice(0, 3)) await user.click(checkbox);
    expect(publish).toBeDisabled();
    await user.click(checkboxes[3]);
    expect(publish).toBeEnabled();
    await user.click(publish);
    await screen.findByRole('link', { name: 'Open frozen edition' });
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

  it.each([
    'api_key',
    'delegated',
  ] as const)('shows the exact reviewed narrative author before acknowledgment for %s', async (credential) => {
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
    const attribution = screen.getByText(/^Analysis Assistant/);
    expect(attribution).toHaveTextContent(
      credential === 'delegated' ? 'Drafted by an agent credential' : 'Written by an agent'
    );
    expect(
      attribution.compareDocumentPosition(
        screen.getByRole('checkbox', { name: /reviewed the narrative/ })
      ) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(artifactsAPI.versions).toHaveBeenLastCalledWith(
      boardIds.narrativeArtifact,
      { cursor: 'older-page' },
      { signal: expect.any(AbortSignal) }
    );
  });

  it('withholds acknowledgment when the exact narrative version cannot be found', async () => {
    vi.mocked(artifactsAPI.versions).mockResolvedValue({
      schema_version: 1,
      items: [versionRead()],
      next_cursor: null,
    });
    renderWithProviders(<PublicationDialog boardId={boardIds.board} disabled={false} />);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('review could not be loaded');
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish edition' })).toBeDisabled();
  });

  it('shows freshness, coherence, older citations, unverified sources and captured warnings for review', async () => {
    const board = versionedBoard();
    board.data.items[1].citations[0].state = 'older';
    vi.mocked(boardsAPI.get).mockResolvedValue(board);
    const chart = chartMaterialization();
    chart.warnings = [
      { code: 'quality_exclusions', message: 'Bad observations excluded.', detail: {} },
    ];
    chart.input_manifest.dependencies = [
      ArtifactDependencyReadSchema.parse({
        edge_kind: 'run',
        run_id: boardIds.board,
        data_revision: 1,
        catalogue_epoch: 1,
      }),
      ArtifactDependencyReadSchema.parse({
        edge_kind: 'data_source',
        data_source_id: boardIds.chartArtifact,
        source_sha256: null,
      }),
    ];
    const narrative = narrativeMaterialization();
    narrative.input_manifest.dependencies = [
      ArtifactDependencyReadSchema.parse({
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
    expect(screen.getByText(/Cites older evidence/)).toBeInTheDocument();
    expect(screen.getAllByText(/Incoherent revisions: Run/)).toHaveLength(2);
    expect(screen.getByText(/Unverified — no retained checksum/)).toBeInTheDocument();
    expect(screen.getByText('Bad observations excluded.')).toBeInTheDocument();
    expect(
      screen.getAllByText('Data: fresh · definition: current · renderer: supported')
    ).toHaveLength(2);
  });

  it('reloads changed inputs and requires all four acknowledgments again', async () => {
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
    await acknowledge(user);
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Reload the board and re-review every item'
    );
    expect(screen.getByRole('button', { name: 'Publish edition' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Reload and re-review' }));
    await waitFor(() => expect(boardsAPI.get).toHaveBeenCalledTimes(2));
    await screen.findByRole('checkbox', { name: /exact versions/ });
    expect(screen.getAllByRole('checkbox').every((box) => !(box as HTMLInputElement).checked)).toBe(
      true
    );
    expect(screen.getByRole('button', { name: 'Publish edition' })).toBeDisabled();
  });

  it('replays the same idempotency key after an unconfirmed response', async () => {
    vi.mocked(reportsAPI.publish)
      .mockRejectedValueOnce(new NetworkError('Lost response'))
      .mockRejectedValueOnce(new APIError(409, 'Busy', { detail: { code: 'command_busy' } }));
    const user = await openReview();
    await acknowledge(user);
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry to recover the same command');
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This command is still running');
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    await screen.findByRole('link', { name: 'Open frozen edition' });
    const calls = vi.mocked(reportsAPI.publish).mock.calls;
    expect(calls[1][2]).toBe(calls[0][2]);
    expect(calls[2][2]).toBe(calls[0][2]);
    expect(calls[1][3]).toBe(`"board:${boardIds.board}:4"`);
  });

  it.each([
    [409, 'publication_item_empty', 'no retained points'],
    [409, 'publication_items_incoherent', 'different revisions of a shared run'],
    [409, 'publication_source_unverified', 'no retained checksum'],
    [403, 'human_publisher_required', 'Only a person using their own scientist session'],
    [503, 'capability_unavailable', 'Reports are not available in this workspace'],
  ])('shows %s %s as a refusal in the dialog', async (status, code, words) => {
    vi.mocked(reportsAPI.publish).mockRejectedValue(
      new APIError(status, 'Refused', { detail: { code } })
    );
    const user = await openReview();
    await acknowledge(user);
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(words);
    expect(screen.queryByRole('link', { name: 'Open frozen edition' })).not.toBeInTheDocument();
  });

  it('starts a new review after closing a successful edition receipt', async () => {
    const user = await openReview();
    await acknowledge(user);
    await user.click(screen.getByRole('button', { name: 'Publish edition' }));
    await screen.findByRole('link', { name: 'Open frozen edition' });
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Publish' }));
    await screen.findByRole('checkbox', { name: /exact versions/ });
    expect(screen.getByRole('button', { name: 'Publish edition' })).toBeDisabled();
    expect(screen.queryByRole('link', { name: 'Open frozen edition' })).not.toBeInTheDocument();
  });

  it('opens from the keyboard, reaches the acknowledgments and restores focus on Escape', async () => {
    renderWithProviders(<PublicationDialog boardId={boardIds.board} disabled={false} />);
    const user = userEvent.setup();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Publish' })).toHaveFocus();
    await user.keyboard('{Enter}');
    const checkbox = await screen.findByRole('checkbox', { name: /reviewed the narrative/ });
    for (let index = 0; index < 12 && document.activeElement !== checkbox; index++)
      await user.tab();
    expect(checkbox).toHaveFocus();
    await user.keyboard(' ');
    expect(checkbox).toBeChecked();
    expect(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Publish edition' })
    ).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish' })).toHaveFocus();
  });
});
