import { LegendComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { describe, expect, it, vi } from 'vitest';
import { seriesOf } from '@/__tests__/chart-series';
import { showChartCursor } from '../chart-cursor';
import { buildMetricPanelOption, PANEL_CHART_HEIGHT_PX, PANEL_WIDTH } from '../metric-panel-option';
import {
  metricPanelInput as input,
  renderedTexts,
  renderMetricPanelSvg as renderSvg,
} from './fixtures/metric-panel-svg';

echarts.use([LegendComponent]);

describe('isolated metric panel readings', () => {
  it('draws the last reading after a gap under the same legend entry as the line', () => {
    const option = buildMetricPanelOption(
      input({
        metricName: 'Glucose',
        points: [
          [212, 1],
          [213, 2],
          [312, null],
          [312, 3],
        ],
        gapSpans: [{ from: 213, to: 312 }],
        xDomain: [0, 312],
        events: [],
        productionBand: null,
      })
    );
    const withLegend = { ...option, legend: {} };

    expect(seriesOf(option).find((entry) => entry.type === 'scatter')).toMatchObject({
      data: [[312, 3]],
      symbol: 'circle',
      symbolSize: 6,
      itemStyle: { color: 'blue', opacity: 1 },
      tooltip: { show: false },
    });
    expect(renderSvg(option)).toMatch(/<path d="M1 0A1 1 0 1 1 1 -0\.0001"[^>]*fill="blue"/);
    expect(renderedTexts(renderSvg(withLegend)).filter((text) => text === 'Glucose')).toHaveLength(
      1
    );
  });

  it('marks a reading between nulls and leaves readings with a connected neighbor bare', () => {
    const option = buildMetricPanelOption(
      input({
        series: [
          {
            key: 'run-a',
            name: 'Run A',
            slot: 1,
            dash: 1,
            dimmed: true,
            points: [
              [0, 1],
              [1, 2],
              [2, null],
              [3, 3],
              [4, null],
              [5, 4],
              [6, null],
            ],
            flaggedPoints: [{ hours: 5, value: 4, quality: 'suspect' }],
            gapSpans: [],
          },
        ],
      })
    );
    expect(seriesOf(option).filter((entry) => entry.type === 'scatter')).toMatchObject([
      { data: [[3, 3]], itemStyle: { color: 'green', opacity: 0.15 } },
      { data: [[5, 4]], itemStyle: { color: 'transparent', borderColor: 'green', opacity: 0.15 } },
    ]);
  });

  it('offers the isolated reading to the axis tooltip once', () => {
    const option = buildMetricPanelOption(
      input({
        metricName: 'Glucose',
        points: [[12, 3]],
        events: [],
        productionBand: null,
      })
    );
    const formatter = vi.fn(() => 'Glucose: 3');
    const chart = echarts.init(document.createElement('div'), undefined, {
      renderer: 'svg',
      width: PANEL_WIDTH,
      height: PANEL_CHART_HEIGHT_PX,
    });
    try {
      chart.setOption({ ...option, tooltip: { trigger: 'axis', showContent: true, formatter } });
      showChartCursor(chart, 12, PANEL_CHART_HEIGHT_PX / 2);

      expect(formatter).toHaveBeenCalledExactlyOnceWith(
        [expect.objectContaining({ seriesName: 'Glucose', value: [12, 3] })],
        expect.any(String),
        expect.any(Function)
      );
    } finally {
      chart.dispose();
    }
  });
});
