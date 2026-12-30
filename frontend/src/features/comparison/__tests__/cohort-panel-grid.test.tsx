import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { CohortPanelGrid } from '../components/cohort-panel-grid';
import { CohortTableSheet } from '../components/cohort-table-sheet';
import { type CohortPanel } from '../lib/compare-cohort';

vi.mock('echarts/core', async (importOriginal) => {
  const { format } = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return { ...echartsCore, format };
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
