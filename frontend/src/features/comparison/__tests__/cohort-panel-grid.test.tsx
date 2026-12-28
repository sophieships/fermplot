import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { finishRendering, liveChart } from '@/__tests__/echarts-core-double';
import { comparisonResponseFixture } from '@/__tests__/fixtures/run';
import * as metricPanel from '@/components/charts/metric-panel';
import { decodeComparison } from '@/lib/api/endpoints/run-series';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { CohortPanelGrid } from '../components/cohort-panel-grid';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import { type CohortPanel, cohortPanels } from '../lib/compare-cohort';
import { treatmentZoomProps } from './compare-view-fixtures';

vi.mock('echarts/core', async (importOriginal) => {
  const { format } = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return { ...echartsCore, format };
});

it('shows decoded comparison origins in point order in the table', () => {
  const runId = 'run-a';
  const comparison = decodeComparison({
    ...comparisonResponseFixture(),
    series: [
      {
        run_id: runId,
        acquisition_id: FIXTURE_ACQUISITION_ID,
        descriptor: fixtureDescriptor(runId, { unit_symbol: 'g/L' }),
        series_id: 'titer',
        variable_name: 'titer',
        variable_display_name: 'Titer',
        unit: 'g/L',
        frame: 'run_relative',
        anchor_event_type: null,
        observation_origins: {
          kind: 'source_cell',
          data_source_id: FIXTURE_ACQUISITION_ID,
          column_name: 'Titer',
          row_steps: [8, -2],
        },
        times: [0, 2],
        values: [1, 2],
        qualities: ['good', 'suspect'],
        source_time_hours: [0, 2],
        timestamps: [null, null],
        gap_after: [false, false],
        median_interval_hours: 2,
        original_point_count: 2,
        downsampled: false,
        summary: null,
      },
    ],
  });
  const [panel] = cohortPanels({
    comparison,
    metricCodes: ['titer'],
    runIds: [runId],
    runStyles: new Map([[runId, { slot: 0, dash: 0, condition: null }]]),
    runNames: new Map([[runId, 'Run A']]),
    units: 'strict',
    mode: 'relative',
  });
  render(
    <CohortTableSheet panel={panel} xMode="relative" clockOriginMs={null} onOpenChange={vi.fn()} />
  );
  const rows = screen.getAllByRole('row');
  expect(rows[1]).toHaveTextContent('Uploaded file · row 8 · Titer');
  expect(rows[2]).toHaveTextContent('Uploaded file · row 6 · Titer');
  expect(rows[2]).toHaveTextContent('suspect');
});

vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({
    chart,
    gutterPx,
    onCursorChange,
    onYScaleChange,
    onExportPng,
    logUnavailableReason,
  }: {
    gutterPx?: number;
    chart: {
      metricName: string;
      series?: { flaggedPoints?: { quality: string }[] }[];
      xAxisName?: string;
      alignedToEvent?: boolean;
      yScale?: 'linear' | 'log';
    };
    onCursorChange?: (hours: number | null) => void;
    onYScaleChange?: (scale: 'linear' | 'log') => void;
    onExportPng?: () => void;
    logUnavailableReason?: string | null;
  }) => (
    <>
      <button
        type="button"
        data-testid="metric-panel"
        data-x-axis-name={chart.xAxisName}
        data-aligned={String(chart.alignedToEvent)}
        data-y-scale={chart.yScale ?? 'linear'}
        data-gutter={gutterPx}
        data-log-reason={logUnavailableReason ?? ''}
        data-flagged={(chart.series ?? [])
          .flatMap((entry) => entry.flaggedPoints ?? [])
          .map((point) => point.quality)
          .join(',')}
        onClick={() => onCursorChange?.(70)}
      />
      <button type="button" onClick={() => onYScaleChange?.('log')}>
        {`${chart.metricName} log`}
      </button>
      <button type="button" onClick={() => onExportPng?.()}>
        {`${chart.metricName} export`}
      </button>
    </>
  ),
}));

const PANEL: CohortPanel = {
  metricCode: 'titer',
  coordinateKey: 'run_relative',
  coordinateLabel: 'Hours from the persisted run origin',
  canUseRunAnnotations: true,
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      seriesId: 'run-a',
      acquisitionId: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor('run-a'),
      seriesName: 'run_a',
      runId: 'run-a',
      runName: 'run_a',
      slot: 0,
      dash: 0,
      condition: null,
      samples: [
        {
          observationOrigin: fixtureOrigin(),
          timestampUtc: null,
          hours: 48,
          timeHours: 48,
          sourceTimeHours: 48,
          value: 4.2,
          quality: 'suspect',
          gapAfter: false,
        },
        {
          observationOrigin: fixtureOrigin(),
          timestampUtc: null,
          hours: 54,
          timeHours: 54,
          sourceTimeHours: 54,
          value: 5.1,
          quality: 'good',
          gapAfter: false,
        },
      ],
      points: [
        [48, 4.2],
        [54, 5.1],
      ],
      gapSpans: [],
      assayPoints: [],
      flaggedPoints: [],
      unit: 'g/L',
      pointCount: 2,
      originalPointCount: 2,
      downsampled: false,
      summary: null,
      toleranceHours: 3,
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [4, 6],
  offline: false,
};

it('reports table truncation and points to the complete panel CSV', () => {
  const [series] = PANEL.series;
  const samples = Array.from({ length: 501 }, (_, hours) => ({ ...series.samples[0], hours }));
  render(
    <CohortTableSheet
      panel={{ ...PANEL, series: [{ ...series, samples }] }}
      xMode="relative"
      clockOriginMs={null}
      onOpenChange={vi.fn()}
    />
  );
  expect(screen.getByRole('dialog')).toHaveAccessibleDescription(
    'First 500 of 501 observations, across 1 independent series. Export the panel as CSV for all of them.'
  );
});

function renderGrid(
  panels: CohortPanel[],
  clock: { xMode: 'relative' | 'clock'; clockOriginMs: number | null } = {
    xMode: 'relative',
    clockOriginMs: null,
  },
  onExportPanel = vi.fn()
) {
  return render(
    <CohortPanelGrid
      panels={panels}
      cohortRunCount={1}
      groupId="cohort-test"
      xDomain={[0, 72]}
      xMode={clock.xMode}
      clockOriginMs={clock.clockOriginMs}
      eventBands={[]}
      units="strict"
      slotColor={() => 'rgb(0, 0, 0)'}
      highlightRunId={null}
      onExportPanel={onExportPanel}
      onExportCsv={vi.fn()}
      onViewAsTable={vi.fn()}
    />
  );
}

describe('CohortPanelGrid flags', () => {
  // Without this the comparison chart draws a default read's `suspect` as ordinary data,
  // which `docs/contracts/run-data.md` forbids.
  it('hands the chart the quality of every non-good point', () => {
    renderGrid([
      {
        ...PANEL,
        series: [
          {
            ...PANEL.series[0],
            flaggedPoints: [
              { hours: 48, value: 4.2, quality: 'suspect' },
              { hours: 54, value: 5.1, quality: 'bad' },
            ],
          },
        ],
      },
    ]);

    expect(screen.getByTestId('metric-panel')).toHaveAttribute('data-flagged', 'suspect,bad');
  });
});

describe('CohortPanelGrid x axis', () => {
  it('keeps the grid zoom when members outlast the treatment grid', async ({ onTestFinished }) => {
    const actual = await vi.importActual<typeof metricPanel>('@/components/charts/metric-panel');
    const panel = vi.spyOn(metricPanel, 'MetricPanel').mockImplementation(actual.MetricPanel);
    onTestFinished(() => panel.mockRestore());
    const grid = (showMembers: boolean) => (
      <CohortPanelGrid
        {...treatmentZoomProps(showMembers)}
        groupId="zoom"
        units="strict"
        onExportPanel={vi.fn()}
        onViewAsTable={vi.fn()}
      />
    );
    const { rerender } = render(grid(false));
    await screen.findByRole('img');
    await finishRendering();
    liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });
    for (const showMembers of [true, false]) {
      rerender(grid(showMembers));
      expect(liveChart().getOption().xAxis).toMatchObject([{ min: 0, max: 23.7 }]);
      expect(liveChart().zoomWindow()).toMatchObject({ start: 25, end: 75 });
    }
  });

  it('names each panel’s x axis by the frame its series came back in', () => {
    const descriptor = fixtureDescriptor('run-a');
    renderGrid([
      {
        ...PANEL,
        series: [
          {
            ...PANEL.series[0],
            descriptor: {
              ...descriptor,
              view: {
                ...descriptor.view,
                frame: 'anchor_relative',
                anchor_event_id: '123e4567-e89b-42d3-a456-426614174009',
                anchor_event_type: 'induction',
                anchor_ts_utc: '2026-01-01T06:00:00Z',
              },
            },
          },
        ],
      },
      PANEL,
    ]);

    const [anchored, runRelative] = screen.getAllByTestId('metric-panel');
    expect(anchored).toHaveAttribute('data-x-axis-name', 'Hours from induction');
    expect(anchored).toHaveAttribute('data-aligned', 'true');
    expect(runRelative).toHaveAttribute('data-x-axis-name', 'Elapsed hours');
    expect(runRelative).toHaveAttribute('data-aligned', 'false');
  });
});

describe('CohortPanelGrid hover', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('leaves value and quality glyph blank outside tolerance while naming the nearest time', async () => {
    const user = userEvent.setup();
    renderGrid([PANEL]);

    const metricPanel = screen.getByTestId('metric-panel');
    fireEvent.mouseEnter(metricPanel.parentElement as HTMLElement);
    fireEvent.mouseMove(screen.getByTestId('cohort-panel-grid'), {
      clientX: 100,
      clientY: 100,
    });
    await user.click(metricPanel);

    // #1267: the message is its own line, so the name beside it is never cut.
    expect(screen.getByTestId('hover-row-detail-run-a')).toHaveTextContent(
      /^no nearby observation · nearest @ 54\.0 h$/
    );
    expect(screen.getByText('run_a')).toHaveTextContent(/^run_a$/);
    expect(screen.getByTestId('hover-row-value-run-a')).toBeEmptyDOMElement();
    expect(screen.queryByText('Suspect')).not.toBeInTheDocument();
  });

  it('keeps the card inside the hovered panel rather than over its neighbour', async () => {
    const user = userEvent.setup();
    renderGrid([PANEL, { ...PANEL, code: 'ph', metricCode: 'ph', name: 'Acidity' }]);

    const columns = new Map([
      ['titer', { left: 0, right: 480 }],
      ['ph', { left: 520, right: 1000 }],
    ]);
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: Element
    ) {
      if (this.getAttribute('data-testid') === 'cohort-panel-grid') {
        return { left: 0, top: 0, right: 1000, bottom: 600, width: 1000, height: 600 } as DOMRect;
      }
      const code = this.getAttribute('data-panel-code');
      const column = code ? columns.get(code) : undefined;
      if (!column) return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 } as DOMRect;
      return {
        left: column.left,
        top: 0,
        right: column.right,
        bottom: 300,
        width: column.right - column.left,
        height: 300,
      } as DOMRect;
    });

    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(360);
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(200);

    const [titer] = screen.getAllByTestId('metric-panel');
    await user.click(titer);
    fireEvent.mouseMove(titer, { clientX: 400, clientY: 120 });

    const card = screen.getByTestId('metric-hover-card');
    expect([card.style.left, card.style.top]).toEqual(['28px', '132px']);
  });
});

describe('CohortPanelGrid clock-time hover', () => {
  const hostZone = process.env.TZ;
  beforeAll(() => {
    process.env.TZ = 'Asia/Kolkata';
  });
  afterAll(() => {
    process.env.TZ = hostZone;
  });

  it('names the zone its header timestamp is read in', async () => {
    const user = userEvent.setup();
    renderGrid([PANEL], { xMode: 'clock', clockOriginMs: Date.UTC(2026, 0, 1, 7) });

    await user.click(screen.getByTestId('metric-panel'));

    // 70 h after 07:00 UTC on 1 Jan is 05:00 UTC on 3 Jan, 10:30 in Kolkata.
    expect(
      within(screen.getByTestId('metric-hover-card')).getByText(/10:30.*GMT\+5:30$/)
    ).toBeInTheDocument();
  });
});

describe('CohortPanelGrid y scale (#895)', () => {
  function withPoints(code: string, name: string, points: [number, number][]): CohortPanel {
    return {
      ...PANEL,
      code,
      metricCode: code,
      name,
      series: [{ ...PANEL.series[0], points }],
    };
  }

  it('switches only the chosen panel to a log axis', () => {
    renderGrid([
      withPoints('titer', 'Titer', [
        [0, 1],
        [12, 1500],
      ]),
      withPoints('dcw', 'Dry Cell Weight', [
        [0, 2],
        [12, 40],
      ]),
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Titer log' }));

    expect(
      screen.getAllByTestId('metric-panel').map((panel) => panel.getAttribute('data-y-scale'))
    ).toEqual(['log', 'linear']);
  });

  it('exports a log panel on its log axis', () => {
    const onExportPanel = vi.fn();
    renderGrid(
      [
        withPoints('titer', 'Titer', [
          [0, 1],
          [12, 1500],
        ]),
      ],
      undefined,
      onExportPanel
    );

    fireEvent.click(screen.getByRole('button', { name: 'Titer log' }));
    fireEvent.click(screen.getByRole('button', { name: 'Titer export' }));

    expect(onExportPanel).toHaveBeenCalledWith('titer', 'log');
  });

  it('keeps a panel with a value at or below zero linear and says why', () => {
    renderGrid([
      withPoints('weight', 'Vessel Weight', [
        [0, 0],
        [6, -0.5],
        [12, 1500],
      ]),
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Vessel Weight log' }));

    const [panel] = screen.getAllByTestId('metric-panel');
    expect(panel).toHaveAttribute('data-y-scale', 'linear');
    expect(panel).toHaveAttribute(
      'data-log-reason',
      'Log needs values above 0; 2 points are 0 or below.'
    );
  });
});

it('gives panels on one time axis one gutter, and follows a scale change', () => {
  const close: CohortPanel = {
    ...PANEL,
    code: 'pressure',
    metricCode: 'pressure',
    name: 'Pressure',
    yDomain: [1013.0101, 1013.0104],
  };
  renderGrid([close, PANEL, { ...PANEL, code: 'other', coordinateKey: 'batch' }]);
  const gutters = () => screen.getAllByTestId('metric-panel').map((panel) => panel.dataset.gutter);
  const [pressure, titer, other] = gutters();
  expect(Number(pressure)).toBeGreaterThan(54);
  expect(titer).toBe(pressure);
  expect(other).toBe('54');
  fireEvent.click(screen.getByRole('button', { name: 'Pressure log' }));
  expect(gutters()).toEqual(['54', '54', '54']);
});
