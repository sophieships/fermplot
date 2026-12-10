import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import { seriesOf } from '@/__tests__/chart-series';
import { showChartCursor } from '../chart-cursor';
import '../run-time-series-chart';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { singleUnitRun } from './fixtures/synthetic-runs';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));
echarts.use([SVGRenderer]);

it('marks a reading after a gap above the marker cutoff and shows its value once in the tooltip', () => {
  const [oxygen, carbonDioxide] = singleUnitRun.variables;
  const data = {
    ...singleUnitRun,
    variables: [
      carbonDioxide,
      {
        ...oxygen,
        times: [...oxygen.times.slice(0, -1), 80],
        gap_after: oxygen.gap_after.map((_, index) => index === 58),
      },
    ],
  };
  const option = buildRunTimeSeriesOption(data, defaultAxisAssignment(data.variables), {
    theme: TEST_CHART_THEME,
    width: 800,
    xDomain: [0, 80],
  });
  expect(seriesOf(option).filter((entry) => entry.type === 'scatter')).toMatchObject([
    {
      name: 'Dissolved Oxygen (%)',
      data: [[80, 41]],
      symbol: 'rect',
      itemStyle: { color: 'green' },
    },
  ]);

  const tooltip = option.tooltip as { formatter: (params: unknown) => string };
  const formatter = vi.fn(tooltip.formatter);
  const chart = echarts.init(document.createElement('div'), undefined, {
    renderer: 'svg',
    width: 800,
    height: 350,
  });
  try {
    chart.setOption({ ...option, tooltip: { ...tooltip, formatter } });
    showChartCursor(chart, 80, 175);

    expect(formatter).toHaveBeenCalledTimes(1);
    const card = document.createElement('div');
    const html = formatter.mock.results[0].value as string;
    card.innerHTML = html.replaceAll('<br/>', '\n');
    expect(card.textContent?.split('\n').filter((row) => row.includes('41'))).toEqual([
      'Dissolved Oxygen (%): 41 %',
    ]);
  } finally {
    chart.dispose();
  }
});
