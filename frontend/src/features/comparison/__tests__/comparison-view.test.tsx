import { act, type RenderOptions, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type * as echarts from 'echarts/core';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mockReplace = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: vi.fn() }),
  useSearchParams: () => mockSearchParams,
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
    compare: vi.fn(),
  },
}));

vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="comparison-chart" />,
}));

import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import ComparisonView, { mostActionableComparisonError } from '../comparison-view';
import {
  connectComparisonChart,
  disconnectComparisonChartGroup,
} from '../components/comparison-charts';
import {
  buildComparisonChartOption,
  buildSmallMultipleChartOption,
  comparisonMetricExtents,
  comparisonSeriesTableRows,
  shouldFallbackToRelativeAlignment,
} from '../lib/comparison-chart-options';

function renderWithProviders(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <ThemeProvider attribute="class" defaultTheme="light">
        {children}
      </ThemeProvider>
    );
  }
  return render(ui, { wrapper: Wrapper, ...options });
}

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const runCId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

const mockRuns = [
  { id: runAId, name: 'Run A', status: 'completed' },
  { id: runBId, name: 'Run B', status: 'running' },
  { id: runCId, name: 'Run C', status: 'failed' },
];

const mockComparison = {
  request: {
    run_ids: [runAId, runBId],
    alignment: 'relative',
    max_points_per_series: 1000,
    metrics: null,
    quality: null,
  },
  alignment: {
    mode: 'relative',
    x_field: 'time_hours',
    sparse: true,
    interpolation: 'none',
  },
  runs: [
    { id: runAId, name: 'Run A', status: 'completed', created_at: '2026-05-01T00:00:00Z' },
    { id: runBId, name: 'Run B', status: 'running', created_at: '2026-05-02T00:00:00Z' },
  ],
  metrics: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      units: ['AU'],
      run_ids: [runAId, runBId],
    },
    {
      variable_name: 'pH',
      variable_display_name: 'pH',
      units: ['pH'],
      run_ids: [runAId],
    },
  ],
  series: [
    {
      run_id: runAId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      points: [{ time_hours: 0, value: 0.5, quality: 'good' }],
      point_count: 1,
      downsampled: false,
    },
    {
      run_id: runBId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      points: [{ time_hours: 0, value: 0.7, quality: 'good' }],
      point_count: 1,
      downsampled: false,
    },
  ],
  missing_series: [{ run_id: runBId, variable_name: 'pH', reason: 'no_numeric_measurements' }],
  warnings: [
    {
      code: 'missing_absolute_timestamps',
      message: 'Some returned points only have relative time_hours.',
      detail: {
        run_id: runBId,
        variable_name: 'OD600',
      },
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  mockSearchParams = new URLSearchParams();
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: mockRuns as never,
    total: 3,
    limit: 50,
    offset: 0,
  });
  vi.mocked(runsAPI.compare).mockResolvedValue(mockComparison as never);
});

describe('ComparisonView', () => {
  it('keeps sparse chart series unsmoothed and single points visible', () => {
    const option = buildComparisonChartOption(
      {
        ...mockComparison,
        series: [
          mockComparison.series[0],
          {
            run_id: runAId,
            variable_name: 'pH',
            variable_display_name: 'pH',
            unit: 'pH',
            points: [{ time_hours: 0, value: 7.1, quality: 'good' }],
            point_count: 1,
            downsampled: false,
          },
        ],
      } as never,
      TEST_CHART_THEME
    );
    const series = option.series as Array<{
      lineStyle: { width: number };
      smooth: boolean;
      showSymbol: boolean;
    }>;

    expect(series[0].smooth).toBe(false);
    expect(series[0].lineStyle.width).toBe(2.5);
    expect(series[1].smooth).toBe(false);
    expect(series[1].showSymbol).toBe(true);
  });

  it('enables crosshair tooltip behavior for overlay comparisons', () => {
    const option = buildComparisonChartOption(mockComparison as never, TEST_CHART_THEME);
    const tooltip = option.tooltip as { axisPointer?: { type?: string } };

    expect(tooltip.axisPointer?.type).toBe('cross');
  });

  it('keeps long overlay legend labels readable in narrow charts', () => {
    const longRunName = 'Fermentation campaign with an exceptionally long batch name';
    const option = buildComparisonChartOption(
      {
        ...mockComparison,
        runs: mockComparison.runs.map((run, index) => ({
          ...run,
          name: index === 0 ? longRunName : run.name,
        })),
      } as never,
      TEST_CHART_THEME
    );
    const legend = option.legend as {
      tooltip?: { confine?: boolean; extraCssText?: string; show?: boolean };
    };
    const [narrowMedia, wideMedia] = option.media as Array<{
      query: { maxWidth?: number; minWidth?: number };
      option: {
        legend: {
          left: number;
          right: number;
          textStyle: { ellipsis: string; overflow: string; width: number };
        };
      };
    }>;
    const [series] = option.series as Array<{ name: string }>;

    expect(legend.tooltip?.show).toBe(true);
    expect(legend.tooltip?.confine).toBe(true);
    expect(legend.tooltip?.extraCssText).toContain('white-space: normal');
    expect(narrowMedia.query.maxWidth).toBe(600);
    expect(narrowMedia.option.legend).toMatchObject({ left: 8, right: 8 });
    // No colour in the media unit: it is merged once and never re-applied, so a
    // colour here would outlive the theme it was read in.
    expect(narrowMedia.option.legend.textStyle).toEqual({
      width: 120,
      overflow: 'truncate',
      ellipsis: '…',
    });
    expect((option.legend as { textStyle: { color: string } }).textStyle.color).toBe(
      TEST_CHART_THEME.foreground
    );
    expect(wideMedia.query.minWidth).toBe(601);
    expect(wideMedia.option.legend.textStyle.width).toBe(260);
    expect(series.name).toContain(longRunName);
  });

  it('filters absolute chart points without timestamps', () => {
    const option = buildComparisonChartOption(
      {
        ...mockComparison,
        alignment: {
          mode: 'absolute',
          x_field: 'ts_utc',
          sparse: true,
          interpolation: 'none',
        },
        series: [
          {
            ...mockComparison.series[0],
            points: [
              {
                time_hours: 0,
                ts_utc: '2026-05-01T00:00:00Z',
                value: 0.5,
                quality: 'good',
              },
              { time_hours: 1, value: 9.9, quality: 'good' },
            ],
          },
        ],
      } as never,
      TEST_CHART_THEME
    );
    const [series] = option.series as Array<{ data: Array<[string | number, number]> }>;

    expect(series.data).toEqual([['2026-05-01T00:00:00Z', 0.5]]);
  });

  it('computes synchronized y-axis extents per metric', () => {
    const extents = comparisonMetricExtents(mockComparison as never);
    expect(extents.get('OD600')).toEqual([0.5, 0.7]);
  });

  it('derives dense table rows from plotted comparison points', () => {
    const rows = comparisonSeriesTableRows(
      {
        ...mockComparison,
        series: [
          {
            ...mockComparison.series[0],
            points: [
              { time_hours: 0, value: 0.5, quality: 'good' },
              { time_hours: 1, value: 0.7, quality: 'suspect' },
            ],
            point_count: 2,
          },
        ],
      } as never,
      new Map([[runAId, 'Run A']])
    );

    expect(rows).toEqual([
      {
        key: `${runAId}-OD600`,
        runId: runAId,
        runName: 'Run A',
        metricName: 'OD600',
        unit: 'AU',
        plottedPoints: 2,
        rawPoints: 2,
        latestValue: 0.7,
        latestLabel: '0.7 AU',
        qualitySummary: 'good 1, suspect 1',
      },
    ]);
  });

  it('shows the pre-decimation count in the raw column', () => {
    const rows = comparisonSeriesTableRows(
      {
        ...mockComparison,
        series: [
          {
            ...mockComparison.series[0],
            points: [
              { time_hours: 0, value: 0.5, quality: 'good' },
              { time_hours: 1, value: 0.7, quality: 'good' },
            ],
            point_count: 2,
            original_point_count: 8400,
            downsampled: true,
          },
        ],
      } as never,
      new Map([[runAId, 'Run A']])
    );

    expect(rows[0].plottedPoints).toBe(2);
    expect(rows[0].rawPoints).toBe(8400);
  });

  it('computes absolute-mode y-axis extents from plotted points only', () => {
    const extents = comparisonMetricExtents({
      ...mockComparison,
      alignment: {
        mode: 'absolute',
        x_field: 'ts_utc',
        sparse: true,
        interpolation: 'none',
      },
      series: [
        {
          ...mockComparison.series[0],
          points: [
            {
              time_hours: 0,
              ts_utc: '2026-05-01T00:00:00Z',
              value: 0.5,
              quality: 'good',
            },
            { time_hours: 1, value: 99, quality: 'good' },
          ],
        },
      ],
    } as never);

    expect(extents.get('OD600')).toEqual([0.45, 0.55]);
  });

  it('detects absolute comparisons that can fall back to relative time', () => {
    expect(
      shouldFallbackToRelativeAlignment({
        ...mockComparison,
        request: {
          ...mockComparison.request,
          alignment: 'absolute',
        },
        alignment: {
          mode: 'absolute',
          x_field: 'ts_utc',
          sparse: true,
          interpolation: 'none',
        },
        series: [
          {
            ...mockComparison.series[0],
            points: [{ time_hours: 0, value: 0.5, quality: 'good' }],
          },
        ],
      } as never)
    ).toBe(true);

    expect(
      shouldFallbackToRelativeAlignment({
        ...mockComparison,
        request: {
          ...mockComparison.request,
          alignment: 'absolute',
        },
        alignment: {
          mode: 'absolute',
          x_field: 'ts_utc',
          sparse: true,
          interpolation: 'none',
        },
        series: [
          {
            ...mockComparison.series[0],
            points: [
              {
                time_hours: 0,
                ts_utc: '2026-05-01T00:00:00Z',
                value: 0.5,
                quality: 'good',
              },
            ],
          },
        ],
      } as never)
    ).toBe(false);
  });

  it('builds compact small-multiple options for a run and metric', () => {
    const option = buildSmallMultipleChartOption(mockComparison as never, TEST_CHART_THEME, {
      runId: runAId,
      metricName: 'OD600',
      yExtent: [0.4, 0.8],
    });
    const series = option.series as Array<{ data: Array<[number, number]> }>;
    const yAxis = option.yAxis as { min: number; max: number };
    const dataZoom = option.dataZoom as Array<{ type: string }>;

    expect(series).toHaveLength(1);
    expect(series[0].data).toEqual([[0, 0.5]]);
    expect(yAxis.min).toBe(0.4);
    expect(yAxis.max).toBe(0.8);
    expect(dataZoom).toEqual([
      { type: 'inside', xAxisIndex: 0, yAxisIndex: 'none', start: 0, end: 100 },
    ]);
  });

  it('connects and disconnects chart groups for synchronized grid interactions', () => {
    const connectGroup = vi.fn();
    const disconnectGroup = vi.fn();
    const chart = { group: undefined } as echarts.EChartsType & { group?: string };

    const cleanupChart = connectComparisonChart(chart, 'comparison-grid-test', connectGroup);
    disconnectComparisonChartGroup('comparison-grid-test', disconnectGroup);

    expect(chart.group).toBe('comparison-grid-test');
    expect(connectGroup).toHaveBeenCalledWith('comparison-grid-test');
    expect(disconnectGroup).toHaveBeenCalledWith('comparison-grid-test');
    cleanupChart();
    expect(chart.group).toBe('');
  });

  it('picks the most actionable error when both comparison requests fail', () => {
    const strictError = new APIError(422, 'Unprocessable Entity', {
      detail: { message: 'Comparison compatibility check failed', warnings: [] },
    });
    const genericError = new Error('Network request failed');

    expect(mostActionableComparisonError(strictError, genericError)).toBe(strictError);
    expect(mostActionableComparisonError(genericError, strictError)).toBe(strictError);
    // Selected wins the tie when neither carries strict-compat detail.
    const otherGeneric = new Error('Other failure');
    expect(mostActionableComparisonError(genericError, otherGeneric)).toBe(genericError);
  });

  it('reports latest table value from plotted absolute points', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&align=absolute`);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      alignment: {
        mode: 'absolute',
        x_field: 'ts_utc',
        sparse: true,
        interpolation: 'none',
      },
      series: [
        {
          ...mockComparison.series[0],
          points: [
            {
              time_hours: 0,
              ts_utc: '2026-05-01T00:00:00Z',
              value: 0.5,
              quality: 'good',
            },
            { time_hours: 1, value: 9.9, quality: 'good' },
          ],
          point_count: 2,
        },
      ],
      missing_series: [],
      warnings: [],
    } as never);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByTestId('comparison-series-table')).toBeInTheDocument();
    });
    // The cell carries the unit now (rule 3), so the bare number is not the text.
    expect(screen.getByText('0.5 AU')).toBeInTheDocument();
    expect(screen.queryByText('9.9 AU')).not.toBeInTheDocument();
  });

  it('renders heading', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByText('Compare Runs')).toBeInTheDocument();
  });

  it('renders run selector with search input', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('run-search-input')).toBeInTheDocument();
    });
  });

  it('displays available runs after load', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByText('Run A')).toBeInTheDocument();
      expect(screen.getByText('Run B')).toBeInTheDocument();
      expect(screen.getByText('Run C')).toBeInTheDocument();
    });
  });

  // The picker is a status render site like any other: it must read the label from
  // lib/status.ts, not print the wire enum the API happens to send.
  it('labels run statuses in the picker in words, not raw enums', async () => {
    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByText('Run A')).toBeInTheDocument();
    });
    const rows = screen.getAllByTestId('run-selector-row');
    expect(rows[0]).toHaveTextContent('Completed');
    expect(rows[1]).toHaveTextContent('Running');
    expect(rows[2]).toHaveTextContent('Failed');
    expect(screen.queryByText('completed')).not.toBeInTheDocument();
  });

  it('filters runs when searching', async () => {
    vi.mocked(runsAPI.list).mockImplementation(async (params) => ({
      runs: (params?.search ? [mockRuns[0]] : mockRuns) as never,
      total: params?.search ? 1 : 3,
      limit: 50,
      offset: 0,
    }));
    renderWithProviders(<ComparisonView />);
    await waitFor(() => screen.getByText('Run A'));

    await userEvent.type(screen.getByTestId('run-search-input'), 'Run A');

    await waitFor(() => {
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: 'Run A' }),
        expect.anything()
      );
      expect(screen.getByText('Run A')).toBeInTheDocument();
      expect(screen.queryByText('Run B')).not.toBeInTheDocument();
    });
  });

  it('coalesces rapid selection changes into a single comparison fetch', async () => {
    vi.useFakeTimers();
    try {
      mockSearchParams = new URLSearchParams({ runs: runAId, align: 'relative' });
      const { rerender } = renderWithProviders(<ComparisonView />);
      await act(async () => {});

      // A deep-linked mount is not delayed.
      expect(runsAPI.compare).toHaveBeenCalledTimes(1);
      vi.mocked(runsAPI.compare).mockClear();

      for (const runs of [
        [runAId, runBId],
        [runAId, runBId, runCId],
        [runBId, runCId],
      ]) {
        mockSearchParams = new URLSearchParams({ runs: runs.join(','), align: 'relative' });
        rerender(<ComparisonView />);
        await act(async () => {
          vi.advanceTimersByTime(100);
        });
      }
      expect(runsAPI.compare).not.toHaveBeenCalled();

      await act(async () => {
        vi.advanceTimersByTime(300);
      });
      expect(runsAPI.compare).toHaveBeenCalledTimes(1);
      expect(runsAPI.compare).toHaveBeenLastCalledWith(
        expect.objectContaining({ run_ids: [runBId, runCId] }),
        expect.anything()
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('loads later server pages in the run selector', async () => {
    vi.mocked(runsAPI.list).mockImplementation(async (params) => ({
      runs: (params?.offset === 50 ? [mockRuns[2]] : [mockRuns[0]]) as never,
      total: 51,
      limit: 50,
      offset: params?.offset ?? 0,
    }));
    renderWithProviders(<ComparisonView />);
    await waitFor(() => expect(screen.getByText('Run A')).toBeInTheDocument());

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));

    await waitFor(() => {
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 50, offset: 50 }),
        expect.anything()
      );
      expect(screen.getByText('Run C')).toBeInTheDocument();
      expect(screen.queryByText('Run A')).not.toBeInTheDocument();
    });

    const runLabel = screen.getByText('Run C').closest('label');
    const checkbox = runLabel?.querySelector('input');
    expect(checkbox).toBeTruthy();
    await userEvent.click(checkbox as HTMLInputElement);

    expect(mockReplace).toHaveBeenCalledWith(
      `/analytics/compare?runs=${encodeURIComponent(runCId)}`
    );
  });

  it('blocks selection after twelve runs', async () => {
    mockSearchParams = new URLSearchParams({
      runs: Array.from(
        { length: 12 },
        (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`
      ).join(','),
    });
    renderWithProviders(<ComparisonView />);
    const runLabel = (await screen.findAllByText('Run A')).find((element) =>
      element.closest('label')
    );
    const checkbox = runLabel?.closest('label')?.querySelector('input');

    expect(screen.getByText('12 selected · max 12')).toBeInTheDocument();
    expect(checkbox).toBeDisabled();
  });

  it('renders alignment mode toggle', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByTestId('alignment-toggle')).toBeInTheDocument();
    expect(screen.getByLabelText('Absolute time')).toBeInTheDocument();
    expect(screen.getByLabelText('Relative time')).toBeInTheDocument();
  });

  it('renders view mode toggle', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByTestId('view-toggle')).toBeInTheDocument();
    expect(screen.getByLabelText('Overlay view')).toBeInTheDocument();
    expect(screen.getByLabelText('Grid view')).toBeInTheDocument();
  });

  it('switches between overlay and grid views without losing selections', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);

    renderWithProviders(<ComparisonView />);

    await userEvent.click(screen.getByLabelText('Grid view'));

    expect(mockReplace).toHaveBeenCalledWith(
      `/analytics/compare?runs=${runAId}%2C${runBId}&metrics=OD600&view=grid`
    );
  });

  it('shows placeholder when no runs selected', async () => {
    renderWithProviders(<ComparisonView />);
    expect(
      screen.getByText('Select runs from the side rail to begin comparison')
    ).toBeInTheDocument();
  });

  it('does not present an empty workspace as a selectable run range', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [],
      total: 0,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<ComparisonView />);

    expect(await screen.findByText('This workspace has no runs to compare')).toBeInTheDocument();
    expect(screen.getAllByText('No runs available')).toHaveLength(2);
    expect(screen.queryByText('0 of 12 selected')).not.toBeInTheDocument();
  });

  it('shows pre-selected runs from URL params', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: mockRuns as never,
      total: 3,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-runs-chips')).toBeInTheDocument();
    });
  });

  it('loads metric selection and comparison table from the backend comparison API', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledWith(
        {
          run_ids: [runAId, runBId],
          alignment: 'absolute',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
      expect(screen.getByTestId('metric-selector')).toBeInTheDocument();
      expect(screen.getByTestId('comparison-series-table')).toBeInTheDocument();
      expect(screen.getByTestId('comparison-chart')).toBeInTheDocument();
      expect(screen.getByTestId('missing-series-list')).toBeInTheDocument();
      expect(screen.getByTestId('comparison-warnings')).toBeInTheDocument();
      expect(screen.getByText('Plotted')).toBeInTheDocument();
      expect(screen.getByText('Raw')).toBeInTheDocument();
      expect(screen.getByText('Quality')).toBeInTheDocument();
      expect(screen.getAllByText('good 1')).toHaveLength(2);
    });
  });

  it('falls back from blank absolute alignment to relative time', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce({
        ...mockComparison,
        request: {
          ...mockComparison.request,
          alignment: 'absolute',
        },
        alignment: {
          mode: 'absolute',
          x_field: 'ts_utc',
          sparse: true,
          interpolation: 'none',
        },
        series: mockComparison.series.map((series) => ({
          ...series,
          points: series.points.map(({ time_hours, value, quality }) => ({
            time_hours,
            value,
            quality,
          })),
        })),
      } as never)
      .mockResolvedValueOnce(mockComparison as never);

    const { rerender } = renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledTimes(2);
      expect(runsAPI.compare).toHaveBeenNthCalledWith(
        1,
        {
          run_ids: [runAId, runBId],
          alignment: 'absolute',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
      expect(runsAPI.compare).toHaveBeenNthCalledWith(
        2,
        {
          run_ids: [runAId, runBId],
          alignment: 'relative',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
      expect(screen.getByTestId('comparison-chart')).toBeInTheDocument();
      expect(screen.getByTestId('alignment-fallback-notice')).toHaveTextContent(
        'Absolute time had no plottable timestamps'
      );
    });
    expect(mockReplace).toHaveBeenCalledWith(
      `/analytics/compare?runs=${runAId}%2C${runBId}&align=relative`
    );

    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&align=relative`);
    rerender(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledTimes(2);
      expect(screen.getByTestId('alignment-fallback-notice')).toHaveTextContent(
        'Absolute time had no plottable timestamps'
      );
    });
  });

  it('renders temporary small-multiples grid from URL view flag', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&view=grid`);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByTestId('small-multiples-grid')).toBeInTheDocument();
      expect(screen.getByTestId('grid-missing-series-summary')).toBeInTheDocument();
      expect(screen.getAllByTestId('small-multiple-panel')).toHaveLength(4);
    });
  });

  it('does not reserve empty grid columns for sparse panel rows', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&view=grid`);
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(1440);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      metrics: [mockComparison.metrics[0]],
      missing_series: [],
      warnings: [],
    } as never);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByTestId('small-multiples-row')).toHaveAttribute('data-columns', '2');
    });
  });

  it('sends comparison context controls with strict compatibility mode from the URL', async () => {
    mockSearchParams = new URLSearchParams(
      `runs=${runAId},${runBId}&anchor=inoculation&phase=production&unit=g%2FL&mode=strict`
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenLastCalledWith(
        {
          run_ids: [runAId, runBId],
          alignment: 'absolute',
          event_anchor: 'inoculation',
          phase_filter: 'production',
          requested_unit: 'g/L',
          compatibility_mode: 'strict',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
    });
    expect(screen.getByTestId('event-anchor-input')).toHaveValue('inoculation');
    expect(screen.getByTestId('phase-filter-input')).toHaveValue('production');
    expect(screen.getByTestId('requested-unit-input')).toHaveValue('g/L');
    expect(screen.getByLabelText('Strict compatibility mode')).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });

  it('explains an empty comparison caused by runs with no measurements', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      metrics: [],
      series: [],
      missing_series: [],
      warnings: [
        {
          code: 'no_curated_measurements',
          message: `Run '${runAId}' has no curated measurements.`,
          detail: { run_id: runAId, unresolved_mapping_count: 17 },
        },
        {
          code: 'no_curated_measurements',
          message: `Run '${runBId}' has no curated measurements.`,
          detail: { run_id: runBId, unresolved_mapping_count: 17 },
        },
      ],
    } as never);

    renderWithProviders(<ComparisonView />);

    const emptyState = await screen.findByTestId('comparison-empty-state');
    expect(emptyState).toHaveAttribute('data-empty-kind', 'no-data');
    expect(screen.getByText('These runs have no measurements yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Data Library' })).toHaveAttribute(
      'href',
      '/data-library'
    );
    expect(screen.queryByText(/No plottable points/)).not.toBeInTheDocument();
    expect(screen.getByTestId('comparison-empty-causes').textContent).toContain('Run A');
  });

  it('names the filter when every point was dropped by the phase filter', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&phase=production`);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      series: [],
      warnings: [
        {
          code: 'missing_phase',
          message: `Run '${runAId}' has no phase 'production'.`,
          detail: { run_id: runAId, phase_filter: 'production' },
        },
      ],
    } as never);

    renderWithProviders(<ComparisonView />);

    const emptyState = await screen.findByTestId('comparison-empty-state');
    expect(emptyState).toHaveAttribute('data-empty-kind', 'filtered');
    expect(screen.getByText('Every point was dropped by the current view')).toBeInTheDocument();
    expect(screen.getByTestId('comparison-empty-causes').textContent).toContain(
      'Clear the phase filter in Context'
    );
  });

  it('labels warnings in words rather than raw codes', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);

    renderWithProviders(<ComparisonView />);

    const warnings = await screen.findByTestId('comparison-warnings');
    expect(warnings.textContent).toContain('No absolute timestamps');
    expect(warnings.textContent).not.toContain('missing_absolute_timestamps');
  });

  it('collapses repeated downsample warnings into one summary card', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    const downsampleWarnings = [runAId, runBId].flatMap((runId) =>
      ['OD600', 'pH', 'agitation'].map((metric) => ({
        code: 'series_downsampled',
        message: `Series '${metric}' for run '${runId}' was downsampled to 1000 points.`,
        detail: { run_id: runId, variable_name: metric },
      }))
    );
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      warnings: [...downsampleWarnings, ...mockComparison.warnings],
    } as never);

    renderWithProviders(<ComparisonView />);

    const warnings = await screen.findByTestId('comparison-warnings');
    // One card per code, not one per series.
    expect(warnings.querySelectorAll('[data-warning-count]')).toHaveLength(2);
    const downsampleCard = screen.getByTestId('comparison-warning-series_downsampled');
    expect(downsampleCard.textContent).toContain('6 series downsampled to 1000 points');
    expect(screen.queryByTestId('comparison-warning-details-series_downsampled')).toBeNull();

    // The non-downsample warning keeps its own banner and needs no disclosure.
    const fallbackCard = screen.getByTestId('comparison-warning-missing_absolute_timestamps');
    expect(fallbackCard.textContent).toContain('Some returned points only have relative');

    await userEvent.click(screen.getByRole('button', { name: 'Show details' }));

    const details = await screen.findByTestId('comparison-warning-details-series_downsampled');
    expect(details.querySelectorAll('li')).toHaveLength(6);
  });

  it('marks the Context fields optional and keeps their placeholders illustrative', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);

    renderWithProviders(<ComparisonView />);

    const anchorInput = await screen.findByTestId('event-anchor-input');
    expect(anchorInput).toHaveAttribute('placeholder', 'e.g. inoculation');
    expect(anchorInput).toHaveValue('');
    expect(screen.getByTestId('phase-filter-input')).toHaveAttribute(
      'placeholder',
      'e.g. production'
    );
    expect(screen.getByTestId('requested-unit-input')).toHaveAttribute('placeholder', 'e.g. g/L');
    expect(screen.getByText(/All optional/)).toBeInTheDocument();
  });

  it('round-trips the context inputs through the URL', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    const user = userEvent.setup();

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByTestId('event-anchor-input')).toBeInTheDocument();
    });

    await user.type(screen.getByTestId('event-anchor-input'), 'inoculation');

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('anchor=inoculation'));
    });
  });

  it('round-trips the compatibility mode through the URL', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    const user = userEvent.setup();

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByLabelText('Strict compatibility mode')).toBeInTheDocument();
    });

    await user.click(screen.getByLabelText('Strict compatibility mode'));

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('mode=strict'));
    });
  });

  it('loads available metrics and selected sparse series for metric URLs', async () => {
    mockSearchParams = new URLSearchParams(
      `runs=${runAId},${runBId}&metrics=OD600,pH&align=absolute`
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledTimes(2);
      expect(runsAPI.compare).toHaveBeenNthCalledWith(
        1,
        {
          run_ids: [runAId, runBId],
          alignment: 'absolute',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
      expect(runsAPI.compare).toHaveBeenNthCalledWith(
        2,
        {
          run_ids: [runAId, runBId],
          metrics: ['OD600', 'pH'],
          alignment: 'absolute',
        },
        expect.objectContaining({ signal: expect.anything() })
      );
      expect(
        screen.getByText('Some returned points only have relative time_hours.')
      ).toBeInTheDocument();
      expect(screen.getByText('Run B: pH')).toBeInTheDocument();
    });
  });

  it('preserves selected-series load errors while keeping available metrics', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(mockComparison as never)
      .mockRejectedValueOnce(new Error('Series failed'));

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByText('Series failed')).toBeInTheDocument();
      expect(screen.getByTestId('metric-selector')).toBeInTheDocument();
      expect(screen.getByText('OD600 (AU)')).toBeInTheDocument();
    });
  });

  it('preserves available-metrics load errors with selected metric URLs', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);
    vi.mocked(runsAPI.compare)
      .mockRejectedValueOnce(new Error('Available metrics failed'))
      .mockResolvedValueOnce(mockComparison as never);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByText('Available metrics failed')).toBeInTheDocument();
    });
  });

  it('labels selected run chips from comparison data when list results omit the run', async () => {
    const staleRunId = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
    mockSearchParams = new URLSearchParams(`runs=${staleRunId}`);
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [] as never,
      total: 0,
      limit: 50,
      offset: 0,
    });
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      request: {
        ...mockComparison.request,
        run_ids: [staleRunId],
      },
      runs: [
        {
          id: staleRunId,
          name: 'Archived Run',
          status: 'completed',
          created_at: '2026-05-03T00:00:00Z',
        },
      ],
      series: [
        {
          ...mockComparison.series[0],
          run_id: staleRunId,
        },
      ],
      missing_series: [],
      warnings: [],
    } as never);

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByTestId(`selected-run-chip-${staleRunId}`)).toHaveTextContent(
        'Archived Run'
      );
    });
  });

  it('surfaces strict compatibility warning details from API errors', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: {
          message: 'Comparison compatibility check failed',
          warnings: [
            {
              code: 'missing_phase',
              message: "Run has no phase 'production'.",
              detail: { run_id: runAId, phase_filter: 'production' },
            },
          ],
        },
      })
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText(
          "Comparison compatibility check failed: missing_phase: Run has no phase 'production'."
        )
      ).toBeInTheDocument();
    });
  });

  it('names runs the way the chips do in warnings and strict errors', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare).mockResolvedValue({
      ...mockComparison,
      warnings: [runAId, runBId].flatMap((runId) =>
        ['OD600', 'pH'].map((metric) => ({
          code: 'series_downsampled',
          message: `Series '${metric}' for run '${runId}' was downsampled to 1000 points.`,
          detail: { run_id: runId, variable_name: metric },
        }))
      ),
    } as never);

    renderWithProviders(<ComparisonView />);

    await screen.findByTestId('comparison-warnings');
    await userEvent.click(screen.getByRole('button', { name: 'Show details' }));

    const details = await screen.findByTestId('comparison-warning-details-series_downsampled');
    expect(details.textContent).toContain("for run 'Run A'");
    expect(details.textContent).toContain("for run 'Run B'");
    expect(details.textContent).not.toContain(runAId);
    expect(details.textContent).not.toContain(runBId);
  });

  it('names runs in strict-mode error text instead of printing their UUIDs', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&mode=strict`);
    vi.mocked(runsAPI.compare).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: {
          message: 'Comparison compatibility check failed',
          warnings: [
            {
              code: 'missing_anchor',
              message: `Run '${runAId}' has no event 'inoculation'.`,
              detail: { run_id: runAId, event_anchor: 'inoculation' },
            },
          ],
        },
      })
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText(
          "Comparison compatibility check failed: missing_anchor: Run 'Run A' has no event 'inoculation'."
        )
      ).toBeInTheDocument();
    });
  });

  it('surfaces strict compatibility warning details for selected metrics', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);
    vi.mocked(runsAPI.compare)
      .mockResolvedValueOnce(mockComparison as never)
      .mockRejectedValueOnce(
        new APIError(422, 'Unprocessable Entity', {
          detail: {
            message: 'Comparison compatibility check failed',
            warnings: [
              {
                code: 'missing_phase',
                message: "Run has no phase 'production'.",
                detail: { run_id: runAId, phase_filter: 'production' },
              },
            ],
          },
        })
      );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText(
          "Comparison compatibility check failed: missing_phase: Run has no phase 'production'."
        )
      ).toBeInTheDocument();
    });
  });

  it('surfaces request-validation details from an array-shaped detail payload', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        // FastAPI request-validation errors are array-shaped, not the strict-compat object.
        detail: [
          { msg: 'field required', loc: ['body', 'run_ids'] },
          { msg: 'incompatible units', loc: ['body', 'requested_unit'] },
        ],
      })
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText('Invalid comparison request: field required; incompatible units')
      ).toBeInTheDocument();
    });
  });

  it('surfaces a string-shaped strict detail payload verbatim', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);
    vi.mocked(runsAPI.compare).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: 'Runs are not comparable in strict mode.',
      })
    );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(screen.getByText('Runs are not comparable in strict mode.')).toBeInTheDocument();
    });
  });

  it('preserves the actionable available error when the selected request fails generically', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);
    vi.mocked(runsAPI.compare)
      .mockRejectedValueOnce(
        new APIError(422, 'Unprocessable Entity', {
          detail: {
            message: 'Comparison compatibility check failed',
            warnings: [
              {
                code: 'missing_phase',
                message: "Run has no phase 'production'.",
              },
            ],
          },
        })
      )
      .mockRejectedValueOnce(new Error('Network request failed'));

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText(
          "Comparison compatibility check failed: missing_phase: Run has no phase 'production'."
        )
      ).toBeInTheDocument();
    });
    expect(screen.queryByText('Network request failed')).not.toBeInTheDocument();
  });

  it('prefers the selected error when it carries the strict detail', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&metrics=OD600`);
    vi.mocked(runsAPI.compare)
      .mockRejectedValueOnce(new Error('Available metrics failed'))
      .mockRejectedValueOnce(
        new APIError(422, 'Unprocessable Entity', {
          detail: {
            message: 'Comparison compatibility check failed',
            warnings: [
              {
                code: 'unit_mismatch',
                message: 'Selected metric units differ.',
              },
            ],
          },
        })
      );

    renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(
        screen.getByText(
          'Comparison compatibility check failed: unit_mismatch: Selected metric units differ.'
        )
      ).toBeInTheDocument();
    });
    expect(screen.queryByText('Available metrics failed')).not.toBeInTheDocument();
  });

  it('ignores stale comparison responses after params change', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}`);

    let resolveFirst: (value: typeof mockComparison) => void = () => {};
    let resolveSecond: (value: typeof mockComparison) => void = () => {};
    vi.mocked(runsAPI.compare)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          }) as never
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          }) as never
      );

    const { rerender } = renderWithProviders(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledTimes(1);
    });

    mockSearchParams = new URLSearchParams(`runs=${runAId},${runBId}&align=relative`);
    rerender(<ComparisonView />);

    await waitFor(() => {
      expect(runsAPI.compare).toHaveBeenCalledTimes(2);
    });

    await act(async () => {
      resolveSecond({
        ...mockComparison,
        metrics: [
          {
            variable_name: 'FreshMetric',
            variable_display_name: 'Fresh Metric',
            units: ['AU'],
            run_ids: [runAId],
          },
        ],
        series: [
          {
            ...mockComparison.series[0],
            variable_name: 'FreshMetric',
            variable_display_name: 'Fresh Metric',
          },
        ],
        missing_series: [],
        warnings: [],
      });
    });

    await waitFor(() => {
      expect(screen.getByText('Fresh Metric (AU)')).toBeInTheDocument();
    });

    await act(async () => {
      resolveFirst({
        ...mockComparison,
        metrics: [
          {
            variable_name: 'StaleMetric',
            variable_display_name: 'Stale Metric',
            units: ['old'],
            run_ids: [runAId],
          },
        ],
        series: [
          {
            ...mockComparison.series[0],
            variable_name: 'StaleMetric',
            variable_display_name: 'Stale Metric',
          },
        ],
        missing_series: [],
        warnings: [],
      });
    });

    expect(screen.queryByText('Stale Metric (old)')).not.toBeInTheDocument();
    expect(screen.getByText('Fresh Metric (AU)')).toBeInTheDocument();
  });

  it('shows pre-selected metrics from URL params', async () => {
    mockSearchParams = new URLSearchParams('metrics=pH,DO');
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-metrics-chips')).toBeInTheDocument();
      expect(screen.getByText('pH')).toBeInTheDocument();
      expect(screen.getByText('DO')).toBeInTheDocument();
    });
  });

  it('shows error state when runs fail to load', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByText('Network error')).toBeInTheDocument();
    });
  });

  it('calls addRun when a run row is clicked', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => screen.getByText('Run A'));

    const rows = screen.getAllByTestId('run-selector-row');
    await userEvent.click(rows[0]);

    expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining(runAId));
  });

  it('removes run chip when X button is clicked', async () => {
    mockSearchParams = new URLSearchParams(`runs=${runAId}`);
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: mockRuns as never,
      total: 3,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-runs-chips')).toBeInTheDocument();
    });

    const removeButton = screen.getByLabelText('Remove Run A');
    await userEvent.click(removeButton);

    expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
  });
});
