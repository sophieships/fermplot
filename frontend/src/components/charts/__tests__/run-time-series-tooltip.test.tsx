import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it, vi } from 'vitest';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import { NO_VALUE } from '@/lib/format-measurement';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';

// The chart import is only for its echarts.use().
vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));

import '../run-time-series-chart';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import type { YAxisScale } from '../metric-panel-option';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { assayOverlay } from './fixtures/assay-overlay';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

echarts.use([SVGRenderer]);

const RENDER_WIDTH = 1200;

describe('the hover tooltip on a log axis, after a zero it cannot draw (#2353)', () => {
  const overlay = assayOverlay([
    [1.5, 0, 'good'],
    [2.5, 6.2, 'good'],
  ]);
  const reported = [
    ['g/L', 0],
    ['mg/L', 6200],
  ] as const;
  overlay.results = overlay.results.map((result, index) => ({
    ...result,
    descriptor: fixtureDescriptor(fourUnitRun.run_id, { unit_symbol: 'g/L' }),
    metric_display_name: 'Titer',
    unit_symbol: reported[index][0],
    value_numeric: reported[index][1],
    canonical_status: 'converted' as const,
    canonical_value_numeric: result.value_numeric,
  }));
  const group = assaySeriesForSnapshot(overlay.results, overlay.samples).series[0];
  const layout = defaultAxisAssignment(fourUnitRun.variables);
  layout.axes[1].variables.push(group.key);

  function tooltipAt(
    hours: number,
    axisScales?: ReadonlyMap<AxisId, YAxisScale>,
    run = fourUnitRun
  ): string {
    const option = buildRunTimeSeriesOption(run, layout, {
      theme: TEST_CHART_THEME,
      width: RENDER_WIDTH,
      overlay,
      axisScales,
    });
    const container = document.createElement('div');
    const chart = echarts.init(container, undefined, {
      renderer: 'svg',
      width: RENDER_WIDTH,
      height: 460,
    });
    try {
      chart.setOption({ ...option, animation: false });
      const [x, y] = chart.convertToPixel({ seriesId: group.key }, [hours, 6.2]);
      chart.dispatchAction({ type: 'showTip', x, y });
      return container.lastElementChild?.textContent ?? '';
    } finally {
      chart.dispose();
    }
  }

  const log = new Map<AxisId, YAxisScale>([[2, 'log']]);

  it.each(['linear', 'log'] as const)('skips only inserted gap points on a %s axis', (scale) => {
    const run = structuredClone(fourUnitRun);
    const ph = run.variables[1];
    ph.times = [0, 5, 6, 7];
    ph.values = [7, 0, null, 6.8];
    ph.gap_after = [true, true, false, false];
    const scales = scale === 'log' ? log : undefined;

    const zero = tooltipAt(5, scales, run);
    expect(zero).toContain('0 pH');
    expect(zero).not.toContain(NO_VALUE);
    expect(tooltipAt(6, scales, run).split(NO_VALUE)).toHaveLength(2);
  });

  it('names the hovered point’s own sample and reported value, as the linear axis does', () => {
    const linear = tooltipAt(2.5);

    expect(linear).toContain('S-1: 6.2 g/L (reported 6200 mg/L)');
    expect(tooltipAt(2.5, log)).toBe(linear);
  });

  it('leaves the dropped point out of the tooltip, as it is left out of the plot', () => {
    for (const hours of [1.5, 2, 2.5]) {
      expect(tooltipAt(hours, log)).not.toMatch(/S-0|not drawn/);
    }
  });
});
