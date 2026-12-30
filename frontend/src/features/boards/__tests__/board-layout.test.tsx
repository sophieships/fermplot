import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import { refusal } from '@/__tests__/fetch-stub';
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
import { renderWithProviders } from '@/__tests__/test-utils';
import type { Theme } from '@/components/theme-provider';
import { KpiPayloadSchema } from '@/lib/validation/artifacts.schema';
import BoardEditorView from '../board-editor-view';
import { BOARD, stubBoardApi } from './board-api-stub';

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

describe.each(['light'] as const)('board editor in the %s theme', (initialTheme) => {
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

describe('board editor load errors', () => {
  const chart = { name: 'Board item 1: Synthetic titer' };

  it('says a foreign or absent board is not visible without echoing the id', async () => {
    api.on('get', BOARD, refusal(404, { code: 'not_found' }));
    await openView();
    expect(
      await screen.findByText('This board is not visible in this workspace.')
    ).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(boardIds.board))).not.toBeInTheDocument();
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
});
