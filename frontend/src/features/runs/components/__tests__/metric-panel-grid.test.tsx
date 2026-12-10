import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { decodeRunData } from '@/lib/api/endpoints/run-series';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
import { buildRunMetricPanels } from '../../lib/run-panel-data';

const state = vi.hoisted(() => ({
  throwFor: new Set<string>(),
  cursorHours: 50,
  nearestCalls: [] as unknown[][],
}));

vi.mock('@/lib/temporal-nearest', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/temporal-nearest')>();
  return {
    ...actual,
    nearestTemporalObservation: <T,>(
      observations: readonly T[],
      cursorHours: number,
      toleranceHours: number,
      hoursOf: (observation: T) => number
    ) => {
      state.nearestCalls.push([observations, cursorHours, toleranceHours, hoursOf]);
      return actual.nearestTemporalObservation(observations, cursorHours, toleranceHours, hoursOf);
    },
  };
});

// The real panel mounts ECharts on a canvas happy-dom cannot paint.
vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({
    chart,
    onCursorChange,
  }: {
    chart: { metricName: string; yScale?: string };
    onCursorChange?: (hours: number | null) => void;
  }) => {
    if (state.throwFor.has(chart.metricName)) throw new Error('Chart engine failed');
    return (
      <button
        type="button"
        data-testid="metric-panel"
        data-metric={chart.metricName}
        data-y-scale={chart.yScale}
        onClick={() => onCursorChange?.(state.cursorHours)}
      />
    );
  },
}));

import { MetricHoverCard } from '@/components/charts/metric-hover-card';
import { MetricPanelGrid, type MetricPanelSpec } from '../metric-panel-grid';
import { MetricTableSheet } from '../metric-table-sheet';

function panel(name: string, overrides: Partial<MetricPanelSpec> = {}): MetricPanelSpec {
  const points: [number, number | null][] = overrides.points ?? [
    [0, 1],
    [6, 2],
  ];
  return {
    descriptor: fixtureDescriptor(),
    descriptors: [fixtureDescriptor()],
    observationOrigins: (overrides.assayPoints ?? points).map((_, index) => fixtureOrigin(index)),
    code: name.toLowerCase(),
    metricCode: name.toLowerCase(),
    name,
    unit: 'g/L',
    points,
    qualities: points.map(() => 'good' as const),
    chartPoints: overrides.chartPoints ?? points,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    toleranceHours: 3,
    footnote: 'showing 2 points',
    ...overrides,
  };
}

function renderGrid(
  panels: MetricPanelSpec[],
  logMetrics?: ReadonlySet<string>,
  seriesSlots: ReadonlyMap<string, number> = new Map()
) {
  return render(
    <MetricPanelGrid
      panels={panels}
      logMetrics={logMetrics}
      groupId="test-group"
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      events={[]}
      productionBand={null}
      // A real colour per slot: an invalid value is dropped from the style attribute.
      slotColor={(slot) => `rgb(${slot}, 0, 0)`}
      seriesSlots={seriesSlots}
      onExportPanel={vi.fn()}
    />
  );
}

beforeEach(() => {
  state.throwFor = new Set();
  state.cursorHours = 50;
  state.nearestCalls = [];
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => vi.restoreAllMocks());

it('renders a decoded run panel and shows the flagged point on hover', async () => {
  const data = decodeRunData({
    ...fixtureRunReadFields,
    run_id: 'run-1',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    samples: [],
    sample_total: 0,
    assay_results: [],
    assay_result_total: 0,
    assay_censored_results: [],
    assay_censored_total: 0,
    metric_definitions: [],
    events: [],
    phases: [],
    warnings: [],
    quality_exclusions: [],
    quality_filter: ['good', 'suspect'],
    unified_time: [0, 6],
    downsampled: false,
    variables: [
      {
        acquisition_id: FIXTURE_ACQUISITION_ID,
        series_id: 'titer',
        variable_name: 'titer',
        variable_display_name: 'Titer',
        descriptor: fixtureDescriptor(undefined, { unit_symbol: 'g/L' }),
        unit: 'g/L',
        observation_origins: {
          kind: 'source_cell',
          data_source_id: FIXTURE_ACQUISITION_ID,
          column_name: 'Titer',
          row_steps: [1, 2],
        },
        times: [0, 6],
        values: [1, 2],
        qualities: ['good', 'suspect'],
        breaks: [[0, 'cadence']],
        median_interval_hours: 6,
        terminal_gap_reason: null,
        original_point_count: 2,
        downsampled: false,
      },
    ],
  });
  state.cursorHours = 6;
  renderGrid(buildRunMetricPanels(data, ['titer'], { series: [], excluded: [] }, 1000));
  const chart = screen.getByTestId('metric-panel');
  expect(chart).toHaveAttribute('data-metric', 'Titer');
  fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
  await userEvent.setup().click(chart);
  expect(screen.getByTestId('metric-hover-card')).toHaveTextContent('Suspect: Titer');
});

describe('MetricPanelGrid partial failure', () => {
  it('keeps one panel’s failure inside that panel', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer'), panel('Lactate')]);

    expect(await screen.findByTestId('metric-panel-failed')).toHaveTextContent(
      'Titer did not load'
    );
    expect(screen.getAllByTestId('metric-panel')).toHaveLength(2);
  });

  it('states what the reader can do, and keeps the exception on the title', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);

    const cause = await screen.findByText(
      'The chart could not be drawn. Retry, or reload the page.'
    );
    expect(cause).toHaveAttribute('title', 'Chart engine failed');
    expect(screen.queryByText('Chart engine failed')).not.toBeInTheDocument();
  });

  it('counts the failures in one banner above the grid', async () => {
    state.throwFor = new Set(['Titer', 'Lactate']);
    renderGrid([panel('Glucose'), panel('Titer'), panel('Lactate')]);

    expect(await screen.findByTestId('panel-failure-banner')).toHaveTextContent(
      '2 of 3 panels failed to draw.'
    );
  });

  it('keeps the swatch and the unit a loaded panel would have shown', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);

    const failed = await screen.findByTestId('metric-panel-failed');
    expect(failed).toHaveTextContent('g/L');
    expect(failed.querySelector('[style*="rgb(1, 0, 0)"]')).not.toBeNull();
  });

  it('takes the swatch from the shared series slot, not the place in this grid (#1266)', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')], undefined, new Map([['titer', 4]]));

    const failed = await screen.findByTestId('metric-panel-failed');
    expect(failed.querySelector('[style*="rgb(4, 0, 0)"]')).not.toBeNull();
  });

  it('has no banner when every panel drew', () => {
    renderGrid([panel('Glucose'), panel('Titer')]);

    expect(screen.queryByTestId('panel-failure-banner')).not.toBeInTheDocument();
  });

  it('leaves the healthy panels mounted while the failed ones are retried', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);
    const user = userEvent.setup();

    await screen.findByTestId('metric-panel-failed');
    const survivor = screen.getByTestId('metric-panel');
    state.throwFor = new Set();
    await user.click(screen.getByRole('button', { name: /Retry failed panel/ }));

    await screen.findAllByTestId('metric-panel');
    const drawn = screen.getAllByTestId('metric-panel');
    expect(drawn).toHaveLength(2);
    expect(drawn).toContain(survivor);
  });

  it('redraws the failed panels on retry', async () => {
    state.throwFor = new Set(['Titer']);
    renderGrid([panel('Glucose'), panel('Titer')]);
    const user = userEvent.setup();

    await screen.findByTestId('metric-panel-failed');
    state.throwFor = new Set();
    await user.click(screen.getByRole('button', { name: /Retry failed panel/ }));

    expect(await screen.findAllByTestId('metric-panel')).toHaveLength(2);
    expect(screen.queryByTestId('panel-failure-banner')).not.toBeInTheDocument();
  });
});

describe('MetricPanelGrid y axis scale (#803)', () => {
  it('logs only the panels whose metric the reader chose', () => {
    renderGrid([panel('Glucose'), panel('Titer')], new Set(['titer']));

    expect(
      screen.getAllByTestId('metric-panel').map((node) => node.getAttribute('data-y-scale'))
    ).toEqual(['linear', 'log']);
  });
});

describe('MetricHoverCard', () => {
  function renderCard(
    rows: React.ComponentProps<typeof MetricHoverCard>['rows'],
    props: Partial<React.ComponentProps<typeof MetricHoverCard>> = {}
  ) {
    return render(
      <MetricHoverCard
        hours={6}
        clockOriginMs={null}
        rows={rows}
        slotColor={(slot) => `rgb(${slot}, 0, 0)`}
        anchor={{ x: 0, y: 0 }}
        {...props}
      />
    );
  }

  it('gives each flagged reading its own quality, not the first one’s', () => {
    renderCard([
      {
        code: 'ph',
        name: 'Acidity',
        unit: null,
        value: 7,
        observationHours: 6,
        nearby: true,
        slot: 0,
        quality: 'suspect',
      },
      {
        code: 'titer',
        name: 'Titer',
        unit: 'g/L',
        value: 2,
        observationHours: 6,
        nearby: true,
        slot: 1,
        quality: 'bad',
      },
    ]);

    const footer = screen.getByTestId('metric-hover-card').lastElementChild;
    expect(footer).toHaveTextContent('Suspect: Acidity');
    expect(footer).toHaveTextContent('Bad: Titer');
    expect(footer).toHaveTextContent('flagged by a quality rule');
  });

  it('says nothing about quality when nothing is flagged', () => {
    renderCard([
      {
        code: 'ph',
        name: 'Acidity',
        unit: null,
        value: 7,
        observationHours: 6,
        nearby: true,
        slot: 0,
      },
    ]);

    expect(screen.queryByText(/flagged by a quality rule/)).not.toBeInTheDocument();
  });

  it('prints the unit beside every value by default', () => {
    renderCard([
      {
        code: 'titer',
        name: 'Titer',
        unit: 'g/L',
        value: 1.427,
        observationHours: 6,
        nearby: true,
        slot: 0,
      },
    ]);

    expect(screen.getByTestId('metric-hover-card')).toHaveTextContent('g/L');
  });

  it('drops the row units when the card carries the unit in its subtitle', () => {
    renderCard(
      [
        {
          code: 'a',
          name: 'run_a',
          unit: 'g/L',
          value: 1.427,
          observationHours: 6,
          nearby: true,
          slot: 0,
        },
        {
          code: 'b',
          name: 'run_b',
          unit: 'g/L',
          value: 2.1,
          observationHours: 6,
          nearby: true,
          slot: 1,
        },
      ],
      { showRowUnits: false, subtitle: 'Product Concentration g/L' }
    );

    expect(screen.getByTestId('hover-card-subtitle')).toHaveTextContent('g/L');
    for (const row of ['1.427', '2.1']) {
      expect(screen.getByText(row).textContent).toBe(row);
    }
  });

  // #894: a grid per row sized its value track from that row alone, and a name that would
  // not shrink pushed the value out of the card and over the name.
  it('gives the values one column of their own', () => {
    renderCard(
      [
        {
          code: 'a',
          name: 'ECP101-SCL01-U08 continuous feed, replicate two',
          unit: 'g/L',
          value: 30.2,
          observationHours: 6,
          nearby: true,
          slot: 0,
        },
        {
          code: 'b',
          name: 'ECP101-SCL01-U03',
          unit: 'g/L',
          value: 29.77,
          observationHours: 6,
          nearby: true,
          slot: 1,
        },
      ],
      { showRowUnits: false }
    );

    const rows = screen.getByTestId('hover-card-rows');
    expect(rows.style.gridTemplateColumns).toBe('16px minmax(0, 1fr) auto 14px');
    for (const row of ['a', 'b']) {
      const value = screen.getByTestId(`hover-row-value-${row}`);
      expect(value).toHaveClass('text-right');
      // `contents`: every row's cells are tracks of the one grid, so the values line up.
      expect(value.parentElement).toHaveClass('contents');
      expect(value.parentElement?.parentElement).toBe(rows);
    }
  });

  it('keeps the unit with the value and puts the observation time on the line below', async () => {
    const user = userEvent.setup();
    renderGrid([
      panel('Titer', {
        points: [
          [48, 4.2],
          [54, 5.1],
        ],
      }),
    ]);

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByTestId('metric-panel'));

    expect(screen.getByTestId('hover-row-value-titer')).toHaveTextContent(/^4\.2 g\/L$/);
    expect(screen.getByTestId('hover-row-detail-titer')).toHaveTextContent(/^@ 48\.0 h$/);
  });

  it('resolves sibling decimated series at their own kept timestamps', async () => {
    const user = userEvent.setup();
    renderGrid([
      panel('Titer', { points: [[50, 4.2]], toleranceHours: 10 }),
      panel('Acidity', { points: [[56, 6.9]], toleranceHours: 10 }),
    ]);

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getAllByTestId('metric-panel')[0]);

    expect(screen.getByTestId('hover-row-value-titer')).toHaveTextContent(/^4\.2 g\/L$/);
    expect(screen.queryByTestId('hover-row-detail-titer')).not.toBeInTheDocument();
    expect(screen.getByTestId('hover-row-value-acidity')).toHaveTextContent(/^6\.9 g\/L$/);
    expect(screen.getByTestId('hover-row-detail-acidity')).toHaveTextContent(/^@ 56\.0 h$/);
  });

  it('names the curated point’s own quality, not the series’ first', async () => {
    const user = userEvent.setup();
    renderGrid([
      panel('Titer', {
        points: [
          [48, 4.2],
          [50, 900],
        ],
        qualities: ['good', 'suspect'],
      }),
    ]);

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByTestId('metric-panel'));

    const card = screen.getByTestId('metric-hover-card');
    expect(card.lastElementChild).toHaveTextContent('Suspect: Titer');
  });

  it('passes the memoised panel tolerance into the linear nearest search', async () => {
    const user = userEvent.setup();
    renderGrid([panel('Titer', { points: [[48, 4.2]], toleranceHours: 2.75 })]);

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 100, clientY: 100 });
    await user.click(screen.getByTestId('metric-panel'));

    expect(state.nearestCalls).toContainEqual([[[48, 4.2]], 50, 2.75, expect.any(Function)]);
  });
});

describe('MetricTableSheet', () => {
  it('puts the unit in the header and never in a cell', () => {
    render(<MetricTableSheet panel={panel('Titer')} clockOriginMs={null} onOpenChange={vi.fn()} />);

    expect(screen.getByRole('columnheader', { name: 'Titer g/L' })).toBeInTheDocument();
    for (const cell of screen.getAllByRole('cell')) {
      expect(cell.textContent).not.toContain('g/L');
    }
  });

  it('keeps its own width against the sheet default', () => {
    render(<MetricTableSheet panel={panel('Titer')} clockOriginMs={null} onOpenChange={vi.fn()} />);

    const sheet = screen.getByTestId('metric-table-sheet');
    expect(sheet).toHaveClass('data-[side=right]:sm:max-w-3xl');
    expect(sheet).not.toHaveClass('data-[side=right]:sm:max-w-sm');
  });

  it('omits the clock column for a run with no absolute start', () => {
    render(<MetricTableSheet panel={panel('Titer')} clockOriginMs={null} onOpenChange={vi.fn()} />);

    expect(screen.queryByRole('columnheader', { name: 'Clock time' })).not.toBeInTheDocument();
  });

  it('lists an offline metric’s results, with their quality as a glyph and a word', () => {
    render(
      <MetricTableSheet
        panel={panel('Optical Density (600nm)', {
          unit: null,
          points: [],
          assayPoints: [{ hours: 6, value: 4.2, quality: 'suspect' }],
        })}
        clockOriginMs={null}
        onOpenChange={vi.fn()}
      />
    );

    expect(screen.getByRole('cell', { name: /Suspect/ })).toBeInTheDocument();
  });

  it('names each curated point’s quality in its own row', () => {
    render(
      <MetricTableSheet
        panel={panel('Titer', {
          points: [
            [0, 1],
            [6, 2],
          ],
          qualities: ['good', 'suspect'],
        })}
        clockOriginMs={null}
        onOpenChange={vi.fn()}
      />
    );

    expect(screen.getByRole('columnheader', { name: 'Quality' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: /Good/ })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: /Suspect/ })).toBeInTheDocument();
  });

  it('renders nothing while no panel is chosen', () => {
    render(<MetricTableSheet panel={null} clockOriginMs={null} onOpenChange={vi.fn()} />);

    expect(screen.queryByTestId('metric-table-sheet')).not.toBeInTheDocument();
  });
});
