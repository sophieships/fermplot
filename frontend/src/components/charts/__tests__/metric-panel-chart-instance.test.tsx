import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { finishRendering, liveChart } from '@/__tests__/echarts-core-double';

// The real `echarts-for-react`, which builds a throwaway chart before the one it keeps; only
// ECharts itself is replaced, since happy-dom cannot paint a canvas.
vi.mock('echarts/core', async () => {
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return echartsCore;
});

import { MetricPanel, type MetricPanelProps } from '../metric-panel';

function chart(overrides: Partial<MetricPanelProps['chart']> = {}): MetricPanelProps['chart'] {
  return {
    metricName: 'Titer',
    unit: 'g/L',
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, 48],
    xMode: 'relative',
    clockOriginMs: null,
    series: [
      { key: 'a', name: 'Run A', slot: 0, points: [[0, 1], [12, 2]], gapSpans: [], flaggedPoints: [] },
      { key: 'b', name: 'Run B', slot: 1, points: [[0, 2], [12, 3]], gapSpans: [], flaggedPoints: [] },
    ],
    ...overrides,
  };
}

function panel(props: Partial<MetricPanelProps> = {}) {
  return (
    <MetricPanel chart={chart()} groupId="panels" footnote={null} cursorHours={null} {...props} />
  );
}

function lineOpacity(name: string) {
  return (liveChart().series(name)?.lineStyle as { opacity?: number } | undefined)?.opacity;
}

describe('MetricPanel on the chart echarts-for-react keeps', () => {
  it('fades the runs behind a pinned run once the chart is ready', async () => {
    render(panel({ dimmedSeriesKeys: new Set(['b']) }));
    await finishRendering();

    expect(lineOpacity('Run B')).toBe(0.15);
    expect(lineOpacity('Run A')).toBe(1);
  });

  it('keeps the zoom window across the first rebuild after zooming', async () => {
    const { rerender } = render(panel());
    await finishRendering();

    liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });
    rerender(panel({ chart: chart({ yScale: 'log' }) }));

    expect(liveChart().zoomWindow()).toMatchObject({ start: 25, end: 75 });
  });
});
