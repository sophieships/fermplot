import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { RunDataResponse, RunDataVariable } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';

interface PlottedOption {
  yAxis: { name?: string; type?: string }[];
  series: { name: string; yAxisIndex?: number }[];
}

const plot = vi.hoisted(() => ({ option: null as PlottedOption | null }));

// happy-dom cannot paint the canvas ECharts mounts, so the drawn option stands in for it.
vi.mock('@/components/charts/echart', () => ({
  EChart: ({ option }: { option: PlottedOption }) => {
    plot.option = option;
    return <div data-testid="run-time-series-chart" />;
  },
}));

import { RunOverlayChart } from '../run-overlay-chart';

function variable(name: string, unit: string | null): RunDataVariable {
  return {
    terminal_gap_reason: null,
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: unit }),
    observation_origins: [0, 6].map((_, index) => fixtureOrigin(index)),
    series_id: name,
    variable_name: name,
    variable_display_name: name.toUpperCase(),
    unit,
    times: [0, 6],
    values: [1, 2],
    qualities: ['good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false],
    gap_reasons: [null, null],
    original_point_count: 2,
    downsampled: false,
  };
}

const slotColor = (slot: number) => `rgb(${slot}, 0, 0)`;

interface OverlayOptions {
  logMetrics?: ReadonlySet<string>;
  onMetricScaleChange?: (codes: readonly string[], scale: 'linear' | 'log') => void;
  seriesSlots?: ReadonlyMap<string, number>;
}

function renderOverlay(variables: RunDataVariable[], options: OverlayOptions = {}) {
  const data: RunDataResponse = {
    ...fixtureRunReadFields,
    run_id: 'run-1',
    downsampled: false,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    samples: [],
    assay_results: [],
    sample_total: 0,
    assay_result_total: 0,
    assay_censored_results: [],
    assay_censored_total: 0,
    events: [],
    phases: [],
    metric_definitions: [],
    unified_time: [0, 6],
    variables,
    quality_filter: ['good', 'suspect'],
    quality_exclusions: [],
    warnings: [],
  };
  return render(
    <RunOverlayChart
      data={data}
      variables={variables}
      assayResults={[]}
      samples={[]}
      slotColor={slotColor}
      seriesSlots={options.seriesSlots ?? new Map()}
      logMetrics={options.logMetrics}
      onMetricScaleChange={options.onMetricScaleChange}
    />
  );
}

async function chart() {
  return await screen.findByTestId('run-time-series-chart');
}

const axisNames = () => plot.option?.yAxis.map((axis) => axis.name);
const plottedSeries = () =>
  plot.option?.series.map((series) => `${series.name} on ${series.yAxisIndex}`);

describe('RunOverlayChart colour order', () => {
  it('keeps the chip order the chart colours by, whatever the units do', async () => {
    renderOverlay([
      variable('od_600', null),
      variable('titer', 'g/L'),
      variable('dry_cell_weight', null),
    ]);

    await chart();
    expect(axisNames()).toEqual(['OD_600, DRY_CELL_WEIGHT', 'TITER (g/L)']);
    expect(plottedSeries()).toEqual(['OD_600 on 0', 'TITER (g/L) on 1', 'DRY_CELL_WEIGHT on 0']);
  });

  it('uses two unit axes and names the series available in Panels', async () => {
    renderOverlay([
      variable('titer', 'g/L'),
      variable('viability', '%'),
      variable('temperature', 'C'),
      variable('feed_rate', 'g/L'),
    ]);

    await chart();
    expect(axisNames()).toEqual(['g/L', 'VIABILITY (%)']);
    expect(plottedSeries()).toEqual([
      'TITER (g/L) on 0',
      'VIABILITY (%) on 1',
      'FEED_RATE (g/L) on 0',
    ]);
    expect(screen.getByText('TEMPERATURE remain in Panels view.')).toBeVisible();
  });

  it('keys every plotted series in the legend, in the colour its chip and panel wear (#1266)', async () => {
    renderOverlay([variable('titer', 'g/L'), variable('viability', '%')], {
      seriesSlots: new Map([
        ['titer', 2],
        ['viability', 0],
      ]),
    });
    await chart();

    const entries = within(screen.getByTestId('overlay-legend')).getAllByRole('listitem');
    expect(entries.map((entry) => entry.textContent)).toEqual(['TITERleft', 'VIABILITYright']);
    expect(
      entries.map(
        (entry) =>
          (entry.querySelector('[aria-hidden="true"]') as HTMLElement).style.backgroundColor
      )
    ).toEqual(['rgb(2, 0, 0)', 'rgb(0, 0, 0)']);
  });
});

describe('RunOverlayChart y axis scale (#803)', () => {
  const NO_UNIT_AXIS = 'OD_600, DRY_CELL_WEIGHT y axis scale';
  const TITER_AXIS = 'TITER y axis scale';

  function threeMetrics(options: OverlayOptions = {}) {
    return renderOverlay(
      [variable('od_600', null), variable('titer', 'g/L'), variable('dry_cell_weight', null)],
      options
    );
  }

  it('reads as Log only when every metric on the axis is logarithmic', async () => {
    threeMetrics({
      logMetrics: new Set(['od_600', 'dry_cell_weight']),
      onMetricScaleChange: vi.fn(),
    });
    await chart();

    const shared = within(screen.getByRole('radiogroup', { name: NO_UNIT_AXIS }));
    const titer = within(screen.getByRole('radiogroup', { name: TITER_AXIS }));
    expect(shared.getByRole('radio', { name: 'Log' })).toHaveAttribute('aria-checked', 'true');
    expect(titer.getByRole('radio', { name: 'Linear' })).toHaveAttribute('aria-checked', 'true');
    expect(plot.option?.yAxis.map((axis) => axis.type)).toEqual(['log', 'value']);
  });

  it('writes every metric on the axis it names, and no other', async () => {
    const onMetricScaleChange = vi.fn();
    threeMetrics({ onMetricScaleChange });
    await chart();

    await userEvent.setup().click(
      within(screen.getByRole('radiogroup', { name: NO_UNIT_AXIS })).getByRole('radio', {
        name: 'Log',
      })
    );

    expect(onMetricScaleChange).toHaveBeenCalledTimes(1);
    expect(onMetricScaleChange).toHaveBeenCalledWith(['od_600', 'dry_cell_weight'], 'log');
  });

  it('stays linear while the axis disagrees, and says why', async () => {
    threeMetrics({ logMetrics: new Set(['od_600']), onMetricScaleChange: vi.fn() });
    await chart();

    const shared = screen.getByRole('radiogroup', { name: NO_UNIT_AXIS });
    expect(within(shared).getByRole('radio', { name: 'Linear' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    expect(shared).toHaveAttribute(
      'title',
      'Log applies to every metric on this axis: OD_600, DRY_CELL_WEIGHT'
    );
    expect(plot.option?.yAxis.map((axis) => axis.type)).toEqual(['value', 'value']);
  });

  it('has no scale control when the page passes no handler', async () => {
    threeMetrics();
    await chart();

    expect(screen.queryByRole('radiogroup', { name: NO_UNIT_AXIS })).not.toBeInTheDocument();
  });
});
