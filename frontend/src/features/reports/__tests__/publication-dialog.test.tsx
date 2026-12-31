import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { artifactDependency, versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  kpiItem,
  kpiMaterialization,
  narrativeMaterialization,
} from '@/__tests__/fixtures/board-test-fixtures';
import {
  frozenTreatments,
  reviewedTreatments,
  TITER_PANEL,
  titerByMethod,
} from '@/__tests__/fixtures/treatment-comparison';
import { jsonResponse } from '@/__tests__/json-response';
import { renderApp } from '@/__tests__/test-app';
import { PublicationDialog } from '@/features/boards/components/publication-dialog';
import {
  BOARD,
  PUBLISH,
  stubPublicationApi,
  unavailable,
  VERSIONS,
  versionPage,
} from './report-api-stub';
import { publishReceipt } from './report-test-fixtures';

let api: ReturnType<typeof stubPublicationApi>;

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div>Chart</div>,
}));

beforeEach(() => {
  api = stubPublicationApi();
});

const boardReads = () => api.requestsTo('get', BOARD).length;

async function renderDialog() {
  const { queryClient } = await renderApp(
    <PublicationDialog boardId={boardIds.board} title="Strain review" disabled={false} />,
    { auth: { role: 'scientist' } }
  );
  await screen.findByRole('button', { name: 'Publish' });
  return queryClient;
}
async function openReview() {
  const client = await renderDialog();
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Publish' }));
  await screen.findByRole('listitem', { name: 'Synthetic titer' });
  return { user, client };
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
    api.serveBoard(boardDetail(undefined, { title: 'Reviewed title' }));
    const { user } = await openReview();
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Publish Reviewed title');
    expect(publishButton()).toBeDisabled();
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    await confirm(user);
    expect(publishButton()).toBeEnabled();
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    expect(screen.getByRole('status')).not.toHaveTextContent(/[0-9a-f]{8}-[0-9a-f]{4}-/);
    expect(api.publications()).toEqual([
      {
        path: `/api/boards/${boardIds.board}/publish`,
        body: {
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
        key: expect.stringMatching(/^ui-/),
        etag: `"board:${boardIds.board}:4"`,
      },
    ]);
  });

  it('keeps every replacement open until the new pins are confirmed', async () => {
    const chart = chartItem({ materialization_id: boardIds.refreshedChart });
    const kpi = kpiItem({ position: 2 });
    const nextKpi = { ...kpi, materialization_id: boardIds.rewrittenNarrative };
    api.serveBoard(
      boardDetail([chartItem(), kpi]),
      boardDetail([chart, kpi]),
      boardDetail([chart, nextKpi])
    );
    api.serveEvidence(
      chartMaterialization(),
      chartMaterialization({ id: boardIds.refreshedChart }),
      kpiMaterialization(),
      { ...kpiMaterialization(), id: boardIds.rewrittenNarrative }
    );
    const { user, client } = await openReview();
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
    expect(api.publications()[0].body.items.map((item) => item.materialization_id)).toEqual([
      boardIds.refreshedChart,
      boardIds.rewrittenNarrative,
    ]);
  });

  it('keeps consent when a refetch resolves the same fixed pin', async () => {
    const fixed = chartItem({ binding: 'pinned', pinned_version_id: boardIds.chartVersion });
    api.serveBoard(boardDetail([fixed]));
    const { user, client } = await openReview();
    await confirm(user);
    await act(() => client.refetchQueries());

    expect(await screen.findByRole('checkbox')).toBeChecked();
    await user.click(publishButton());
    await screen.findByRole('link', { name: 'Open the published report' });
    expect(api.publications()[0].body.items[0].materialization_id).toBe(boardIds.chart);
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
    api.on(
      'get',
      VERSIONS,
      inTurn(versionPage([versionRead()], 'older-page'), versionPage([reviewed]))
    );
    await openReview();
    expect(screen.getByText(/^Analysis Assistant/)).toHaveTextContent(
      'Drafted by an agent credential'
    );
    const older = api.lastRequest('get', VERSIONS);
    expect(older.pathParams.artifact_id).toBe(boardIds.narrativeArtifact);
    expect(older.query.get('cursor')).toBe('older-page');
  });

  it('cancels the narrative version search when the dialog is dismissed', async () => {
    const older = deferredReply<never>().promise;
    api.on('get', VERSIONS, inTurn(versionPage([versionRead()], 'older-page'), older));
    await renderDialog();
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }));
    await waitFor(() => expect(api.requestsTo('get', VERSIONS)).toHaveLength(2));
    const { signal } = api.lastRequest('get', VERSIONS);
    expect(signal?.aborted).toBe(false);

    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(signal?.aborted).toBe(true));
  });

  it('withholds the confirmation and says why when the narrative version cannot be found', async () => {
    api.on('get', VERSIONS, versionPage([versionRead()]));
    await renderDialog();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The reviewed narrative version is unavailable.'
    );
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
  });

  it('names the item whose saved evidence cannot be read', async () => {
    api.serveEvidence(narrativeMaterialization());
    await renderDialog();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The saved evidence of Synthetic titer is unavailable.'
    );
    expect(publishButton()).toBeDisabled();
  });

  it('says the board could not be loaded when the board request fails', async () => {
    api.on('get', BOARD, unavailable());
    await renderDialog();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Publish' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The server is unavailable. Try again shortly.'
    );
    expect(publishButton()).toBeDisabled();

    const reads = boardReads();
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(boardReads()).toBeGreaterThan(reads));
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
    api.serveEvidence(chart, narrative);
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
    const board = boardDetail();
    board.items[1].citations[0].state = 'older';
    api.serveBoard(board);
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
    api.serveEvidence(chartMaterialization(), narrativeMaterialization(boardIds.refreshedChart));
    await openReview();
    expect(
      screen.getByText(
        'The saved text cites other evidence than this board records. Rebind the citations on the board before publishing.'
      )
    ).toBeInTheDocument();
    expect(publishButton()).toBeDisabled();
  });

  it('blocks a treatment comparison whose charts have no mean to draw', async () => {
    const live = reviewedTreatments();
    for (const line of live.treatment_series!)
      if (line.panel_id === TITER_PANEL) line.mean.fill(null);
    const chart = chartMaterialization({
      payload: frozenTreatments(live, { panel_ids: [TITER_PANEL] }),
    });
    api.serveEvidence(chart, narrativeMaterialization());
    await openReview();
    expect(screen.getByText('This item has no data to show.')).toBeVisible();
    expect(publishButton()).toBeDisabled();
  });

  it('blocks an item with no data to show', async () => {
    const chart = chartMaterialization();
    chart.payload = { ...chart.payload, series: [], retained_point_count: 0 };
    api.serveEvidence(chart, narrativeMaterialization());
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
    api.serveEvidence(
      chartMaterialization({ payload_bytes: bytes - narrative.payload_bytes }),
      narrative
    );
    await openReview();
    for (const said of screen.getAllByText(
      `These items hold ${sizes}. Remove an item before publishing.`
    ))
      expect(said).toBeVisible();
    expect(publishButton()).toBeDisabled();
  });

  it.each([
    [13, 100, /^These items draw 26 charts; a published report holds 24\./],
    [2, 200_000, /^These items hold 400,000 points; a published report holds/],
  ])(
    'counts the %i charts and %i points of each saved treatment comparison',
    async (charts, points, said) => {
      const live = titerByMethod(charts);
      const payload = {
        ...frozenTreatments(live, {
          panel_ids: live.treatment_grids!.map(({ panel_id }) => panel_id),
        }),
        retained_point_count: points,
      };
      api.serveBoard(boardDetail([chartItem(), kpiItem()]));
      api.serveEvidence(chartMaterialization({ payload }), { ...kpiMaterialization(), payload });
      await openReview();
      for (const text of screen.getAllByText(said)) expect(text).toBeVisible();
      expect(publishButton()).toBeDisabled();
    }
  );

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
    api.serveEvidence(chart, narrativeMaterialization());
    await openReview();
    expect(visibleText(screen.getByRole('dialog'))).toContain(
      '2 source files, all with verified checksums.'
    );
  });

  it.each([
    ['data_state', '__proto__'],
    ['data_state', 'recomputing'],
    ['reasons', '__proto__'],
    ['reasons', 'recomputing'],
  ])('blocks publishing when freshness %s contains %s', async (field, value) => {
    const chart = chartMaterialization();
    Reflect.set(chart.freshness, field, field === 'reasons' ? [value] : value);
    api.serveBoard(boardDetail([chartItem()]));
    api.serveEvidence(chart);
    const { user } = await openReview();
    expect(
      within(screen.getByRole('listitem', { name: 'Synthetic titer' })).getByText(
        'Freshness unknown'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /I have reviewed/ })).toBeNull();
    expect(publishButton()).toBeDisabled();
    await user.click(publishButton());
    expect(api.publications()).toEqual([]);
  });

  it('lists captured warnings without blocking', async () => {
    const chart = chartMaterialization();
    chart.warnings = [
      { code: 'quality_exclusions', message: 'Bad observations excluded.', detail: {} },
    ];
    api.serveEvidence(chart, narrativeMaterialization());
    const { user } = await openReview();
    expect(screen.getByRole('listitem', { name: 'Synthetic titer' })).toHaveTextContent(
      'Check before publishing'
    );
    expect(screen.getByText('Bad observations excluded.')).toBeInTheDocument();
    await confirm(user);
    expect(publishButton()).toBeEnabled();
  });

  it('says why a viewer cannot publish', async () => {
    api.serveReportOperations('reports.read');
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
    api.on('post', PUBLISH, refusal(status, { code }));
    const { user } = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByText('The board changed. Reload it to continue.')).toBeVisible();
    expect(publishButton()).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Reload' }));
    await waitFor(() => expect(boardReads()).toBe(2));
    expect(await screen.findByRole('checkbox', { name: /I have reviewed/ })).not.toBeChecked();
    expect(publishButton()).toBeDisabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('retries the original publication after reopening on a newer board', async () => {
    api.on(
      'post',
      PUBLISH,
      inTurn(
        () => Promise.reject(new TypeError('Lost response')),
        refusal(409, { code: 'command_busy' }),
        jsonResponse({ detail: 'Rate limit exceeded', limit: '5/minute' }, { status: 429 }),
        publishReceipt()
      )
    );
    const { user } = await openReview();
    await confirm(user);
    await user.click(publishButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Retry to recover the same command');
    await user.keyboard('{Escape}');
    api.serveBoard(
      boardDetail([chartItem({ caption: 'Updated caption.' })], { record_revision: 5 })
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
    const [first] = api.publications();
    expect(api.publications()).toEqual([first, first, first, first]);
  });

  it.each([
    [409, 'publication_item_empty', 'no retained points'],
    [403, 'human_publisher_required', 'Only a person using their own scientist session'],
    [503, 'capability_unavailable', 'Reports are not available in this workspace'],
  ])('shows %s %s as a refusal in the dialog', async (status, code, words) => {
    api.on('post', PUBLISH, refusal(status, { code }));
    const { user } = await openReview();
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
    api.on('post', PUBLISH, receipt);
    const { user } = await openReview();
    await confirm(user);
    await user.click(publishButton());

    expect(await screen.findByText('The report link is unavailable.')).toBeInTheDocument();
    expect(
      within(screen.getByRole('dialog')).queryByRole('button', { name: 'Publish' })
    ).toBeNull();
  });

  it('starts a new review after closing a published receipt', async () => {
    const { user } = await openReview();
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
