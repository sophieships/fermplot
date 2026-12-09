import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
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
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { KpiPayloadSchema } from '@/lib/validation/artifacts.schema';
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
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));
vi.mock('@/components/charts/echart', () => ({
  EChart: () => <div data-testid="effects-plot" />,
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard());
  vi.mocked(artifactsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
  vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
    id === boardIds.narrative ? narrativeMaterialization() : chartMaterialization()
  );
});

describe('board editor layout', () => {
  it('pairs consecutive half-width items and starts a new row at a page break', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
        boardDetail(
          [false, false, false, true].map((page_break_before, index) =>
            chartItem({
              item_key: `figure-${index}`,
              title: `Figure ${index + 1}`,
              layout: { width: 'half', page_break_before },
            })
          )
        )
      )
    );
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    const [first, second, third, fourth] = await screen.findAllByRole('article', {
      name: /Board item \d: Figure/,
    });
    expect(first?.parentElement).toHaveClass('md:grid-cols-2');
    expect(first).not.toHaveClass('md:col-span-2');
    expect(second).not.toHaveClass('md:col-span-2');
    expect(third).toHaveClass('md:col-span-2');
    expect(fourth).toHaveClass('md:col-span-2', 'print:break-before-page');
  });

  it('keeps every item, its evidence and its controls reachable', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    await screen.findByRole('article', { name: 'Board item 2: Interpretation' });
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Move up' })).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Citations of Interpretation' })).toBeInTheDocument();
  });

  it('names a document narrative and links to its artifact from its options', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    const narrative = await screen.findByRole('article', { name: 'Board item 2: Interpretation' });

    expect(within(narrative).getByRole('heading', { name: 'Interpretation' })).toBeInTheDocument();
    const options = within(narrative).getByText('Item options').closest('details') as HTMLElement;
    expect(within(options).getByRole('link', { name: 'Open Interpretation' })).toHaveAttribute(
      'href',
      `/artifacts/${boardIds.narrativeArtifact}`
    );
  });

  it("reads as a document: no provenance, and status folded under each item's options", async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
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

  it('scrolls a wide retained-point table inside its own container', async () => {
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
    await screen.findByTestId('chart');

    const table = screen.getAllByRole('table')[0];
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
  });

  it('shows the run and retained value and reveals copyable provenance for one row at a time', async () => {
    const user = userEvent.setup();
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([kpiItem()])));
    vi.mocked(artifactsAPI.materialization).mockResolvedValue(kpiMaterialization());
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    const kpi = await screen.findByRole('article', { name: 'Board item 1: Mean titer' });
    const table = await within(kpi).findByRole('table');
    expect(within(kpi).getByRole('region', { name: 'Reported statistic' })).toHaveTextContent(
      'Mean — Mean - all blocks - all roles'
    );
    expect(table.closest('.overflow-x-auto')).not.toBeNull();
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
    vi.mocked(boardsAPI.get).mockResolvedValue(versionedBoard(boardDetail([kpiItem()])));
    const materialization = kpiMaterialization([
      { run_label: 'KOM510-OPT03-U01', value: 1.234, block_label: 'Week 1' },
      { run_label: 'KOM510-OPT03-U03', value: 2.859, block_label: 'Week 2' },
    ]);
    vi.mocked(artifactsAPI.materialization).mockResolvedValue({
      ...materialization,
      payload: {
        ...KpiPayloadSchema.parse(materialization.payload),
        statistic: 'maximum',
        value: 2.859,
        unit_symbol: 'g/L',
      },
    });
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);

    const statistic = await screen.findByRole('region', { name: 'Reported statistic' });
    expect(statistic).toHaveTextContent('2.859 g/L · KOM510-OPT03-U03');
    expect(statistic).toHaveTextContent('Maximum — Mean - all blocks - all roles');
  });
});

describe.each(['light', 'dark'] as const)('board editor in the %s theme', (initialTheme) => {
  it('states freshness, binding and citation state in words, never in colour alone', async () => {
    vi.mocked(boardsAPI.get).mockResolvedValue(
      versionedBoard(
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
      )
    );
    vi.mocked(artifactsAPI.materialization).mockImplementation(async (id: string) =>
      id === boardIds.narrative
        ? narrativeMaterialization()
        : chartMaterialization({ payload: flaggedSeriesFixture() })
    );
    await renderWithProviders(<BoardEditorView boardId={boardIds.board} />, { initialTheme });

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
  vi.mocked(boardsAPI.get).mockResolvedValue(
    versionedBoard(boardDetail([chartItem({ kind: 'effects:v1', title: 'Saved fit' })]))
  );
  vi.mocked(artifactsAPI.materialization).mockResolvedValue(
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

  await renderWithProviders(<BoardEditorView boardId={boardIds.board} />);
  const card = within(await screen.findByRole('article', { name: 'Board item 1: Saved fit' }));
  expect(await card.findByRole('heading', { name: 'Frozen titer' })).toBeVisible();
  expect(card.getByRole('region', { name: 'Terms for Frozen titer' })).toHaveTextContent(
    'Temperature'
  );
  expect(card.getByRole('table', { name: /cell means/i })).toHaveTextContent('0.1');
});
