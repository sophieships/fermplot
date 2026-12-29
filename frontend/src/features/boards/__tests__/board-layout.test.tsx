import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { freshness } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  kpiItem,
  kpiMaterialization,
  narrativeItem,
  narrativeMaterialization,
} from '@/__tests__/fixtures/board-test-fixtures';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { Theme } from '@/components/theme-provider';
import { MATERIALIZATION, unavailable } from '@/features/artifacts/__tests__/artifact-api-stub';
import { KpiPayloadSchema } from '@/lib/validation/artifacts.schema';
import BoardEditorView from '../board-editor-view';
import { BOARD, boardReply, stubBoardApi } from './board-api-stub';

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));
vi.mock('@/components/charts/echart', () => ({
  EChart: () => <div data-testid="effects-plot" />,
}));

let api: ReturnType<typeof stubBoardApi>;

beforeEach(() => {
  api = stubBoardApi();
});

const openView = (initialTheme?: Theme) =>
  renderWithProviders(<BoardEditorView boardId={boardIds.board} />, {
    auth: { role: 'technician' },
    initialTheme,
  });

describe('board editor layout', () => {
  it('keeps every item, its evidence and its controls reachable', async () => {
    await openView();

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Move up' })).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Citations of Interpretation' })).toBeInTheDocument();
  });

  it('names a document narrative and links to its artifact from its options', async () => {
    await openView();
    const narrative = await screen.findByRole('article', { name: 'Board item 2: Interpretation' });

    expect(within(narrative).getByRole('heading', { name: 'Interpretation' })).toBeInTheDocument();
    const options = within(narrative).getByText('Item options').closest('details') as HTMLElement;
    expect(within(options).getByRole('link', { name: 'Open Interpretation' })).toHaveAttribute(
      'href',
      `/artifacts/${boardIds.narrativeArtifact}`
    );
  });

  it("reads as a document: no provenance, and status folded under each item's options", async () => {
    await openView();
    const chart = await screen.findByRole('article', { name: 'Board item 1: Synthetic titer' });
    await screen.findByTestId('chart');

    expect(screen.queryByRole('region', { name: 'Provenance' })).not.toBeInTheDocument();
    const options = within(chart).getByText('Item options').closest('details');
    expect(options).not.toHaveAttribute('open');
    expect(
      within(options as HTMLElement).getByRole('combobox', { name: 'Binding' })
    ).toBeInTheDocument();
    expect(
      within(options as HTMLElement).getByRole('button', { name: 'Move up' })
    ).toBeInTheDocument();
    expect(within(chart).getByRole('textbox', { name: 'Caption' }).closest('details')).toBeNull();
  });

  it('shows the run and retained value and reveals copyable provenance for one row at a time', async () => {
    const user = userEvent.setup();
    api.serveBoard(boardDetail([kpiItem()]));
    api.serveEvidence(kpiMaterialization());
    await openView();

    const kpi = await screen.findByRole('article', { name: 'Board item 1: Mean titer' });
    const table = await within(kpi).findByRole('table');
    expect(within(kpi).getByRole('region', { name: 'Reported statistic' })).toHaveTextContent(
      'Mean — Mean - all blocks - all roles'
    );
    const headers = within(table)
      .getAllByRole('columnheader')
      .map((header) => header.textContent);
    expect(headers).toEqual(['Run', 'Retained scalar(g/L-artifact)']);
    const first = within(within(table).getByRole('row', { name: /KOM510-OPT03-U01/ }));
    const second = within(within(table).getByRole('row', { name: /KOM510-OPT03-U02/ }));
    expect(first.getByText('KOM510-OPT03-U01')).toBeVisible();
    expect(second.getByText('KOM510-OPT03-U02')).toBeVisible();
    expect(first.getByRole('cell', { name: '12.34' })).toBeVisible();
    expect(second.getByRole('cell', { name: '567.8' })).toBeVisible();
    expect(first.getByText('Control - Week 1')).toBeVisible();
    expect(second.getByText('Treatment - Week 2')).toBeVisible();
    expect(within(table).queryByText('64810e7e-e135-4bac-88bb-76d9e68a1663')).toBeNull();

    const pins = [
      ['Execution', '4bcec351-40ef-4434-82a9-956ea2fdc9fa'],
      ['Result', 'ad8c2049-cac2-4c72-9093-2dee4e5762b9'],
      ['Input manifest', '85c808a0-ec2a-4f30-bb71-acf782c3e761'],
    ] as const;
    for (const [, id] of pins) expect(first.queryByText(id)).not.toBeInTheDocument();
    await user.click(first.getByRole('button', { name: 'Provenance for KOM510-OPT03-U01' }));
    for (const [label, id] of pins) {
      expect(first.getByText(id)).toBeVisible();
      await user.click(first.getByRole('button', { name: `Copy ${label} ID` }));
      expect(await navigator.clipboard.readText()).toBe(id);
    }
    expect(second.queryByRole('button', { name: 'Copy Execution ID' })).not.toBeInTheDocument();
  });

  it('shows the maximum with its contributing run in the card headline', async () => {
    api.serveBoard(boardDetail([kpiItem()]));
    const materialization = kpiMaterialization([
      { run_label: 'KOM510-OPT03-U01', value: 1.234, block_label: 'Week 1' },
      { run_label: 'KOM510-OPT03-U03', value: 2.859, block_label: 'Week 2' },
    ]);
    api.serveEvidence({
      ...materialization,
      payload: {
        ...KpiPayloadSchema.parse(materialization.payload),
        statistic: 'maximum',
        value: 2.859,
        unit_symbol: 'g/L',
      },
    });
    await openView();

    const statistic = await screen.findByRole('region', { name: 'Reported statistic' });
    expect(statistic).toHaveTextContent('2.859 g/L · KOM510-OPT03-U03');
    expect(statistic).toHaveTextContent('Maximum — Mean - all blocks - all roles');
  });
});

describe.each(['light', 'dark'] as const)('board editor in the %s theme', (initialTheme) => {
  it('states freshness, binding and citation state in words, never in colour alone', async () => {
    api.serveBoard(
      boardDetail([
        chartItem({
          freshness: freshness({ data_state: 'stale', reasons: ['catalogue_changed'] }),
        }),
        narrativeItem({
          citations: [
            {
              evidence_item_key: 'comparison',
              artifact_id: boardIds.chartArtifact,
              version_id: boardIds.chartVersion,
              materialization_id: boardIds.chart,
              payload_hash: 'a'.repeat(64),
              state: 'older',
            },
          ],
        }),
      ])
    );
    api.serveEvidence(
      narrativeMaterialization(),
      chartMaterialization({ payload: flaggedSeriesFixture() })
    );
    await openView(initialTheme);

    const narrative = await screen.findByRole('article', {
      name: 'Board item 2: Interpretation',
    });
    expect(screen.getByTitle('Data changed: the unit catalog changed')).toBeInTheDocument();
    expect(screen.getAllByText('Follows the artifact').length).toBeGreaterThan(0);
    expect(screen.getByText('Cites older evidence')).toBeInTheDocument();
    expect(within(narrative).getByText('Written by a person')).toBeInTheDocument();

    const qualityCell = within(screen.getAllByRole('table')[0]).getAllByText('Suspect')[0];
    expect(qualityCell.parentElement?.textContent).toContain('!');
  });
});

it('renders the frozen response label, terms and means on the board', async () => {
  const response = { ...effectsPayload.responses[0], label: 'Frozen titer', choices: [] };
  api.serveBoard(boardDetail([chartItem({ kind: 'effects:v1', title: 'Saved fit' })]));
  api.serveEvidence(
    chartMaterialization({
      payload: {
        kind: 'effects:v1',
        schema_version: 1,
        capture_id: boardIds.chart,
        cause: 'artifact',
        analysis_plan_revision: response.analysis_plan_revision,
        convention_version: response.convention_version,
        model_version: effectsPayload.model_version,
        inputs_digest: response.inputs_digest,
        response,
      },
    })
  );

  await openView();
  const card = within(await screen.findByRole('article', { name: 'Board item 1: Saved fit' }));
  expect(await card.findByRole('heading', { name: 'Frozen titer' })).toBeVisible();
  expect(card.getByRole('region', { name: 'Terms for Frozen titer' })).toHaveTextContent(
    'Temperature'
  );
  expect(card.getByRole('table', { name: /cell means/i })).toHaveTextContent('0.1');
});

describe('board editor load errors', () => {
  const UNAVAILABLE = 'The server is unavailable. Try again shortly.';
  const chart = { name: 'Board item 1: Synthetic titer' };

  it('says a foreign or absent board is not visible without echoing the id', async () => {
    api.on('get', BOARD, refusal(404, { code: 'not_found' }));
    await openView();
    expect(
      await screen.findByText('This board is not visible in this workspace.')
    ).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(boardIds.board))).not.toBeInTheDocument();
  });

  it('shows a failed board read and loads the board on retry', async () => {
    api.on('get', BOARD, inTurn(unavailable(), boardReply()));
    await openView();
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('article', chart)).toBeInTheDocument();
  });

  it('reports an unavailable item’s evidence rather than drawing nothing', async () => {
    api.serveBoard(boardDetail([chartItem()]));
    api.serveEvidence();
    await openView();
    await screen.findByRole('article', chart);
    expect(
      await screen.findByText(
        'The evidence this item shows is no longer visible in this workspace.'
      )
    ).toBeInTheDocument();
  });

  it('shows a failed evidence read and draws the item on retry', async () => {
    api.serveBoard(boardDetail([chartItem()]));
    api.on('get', MATERIALIZATION, inTurn(unavailable(), chartMaterialization()));
    await openView();
    await screen.findByRole('article', chart);
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).toBeNull();
  });
});
