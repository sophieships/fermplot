import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { finishRendering, liveChart } from '@/__tests__/echarts-core-double';
import { FigureGrid } from '@/components/charts/figure-menu';
import { MetricPanel } from '@/components/charts/metric-panel-chart';
import ArtifactChartCanvas from '../components/artifact-chart-canvas';

vi.mock('echarts/core', async (importOriginal) => {
  const real = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return {
    ...echartsCore,
    format: real.format,
    use: real.use,
    init: (element: HTMLElement, theme: undefined, opts?: { renderer?: 'svg' | 'canvas' }) =>
      opts?.renderer === 'svg' ? real.init(element, theme, opts) : echartsCore.init(element),
  };
});

async function download(label: string) {
  await finishRendering();
  const downloads = captureDownloads();
  await userEvent.click(screen.getByRole('button', { name: label }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Export SVG' }));
  await waitFor(() => expect(downloads).toHaveLength(1));
  const svg = await (downloads[0].source as Blob).text();
  const xml = new DOMParser().parseFromString(svg, 'image/svg+xml');
  const { csv } = JSON.parse(xml.querySelector('metadata')!.textContent!) as { csv: string };
  return { svg, xml, csv };
}

it('saves only the selected hours of an evidence chart', async () => {
  render(
    <ArtifactChartCanvas
      render={{ width: 480, height: 300, locale: 'en', timeZone: 'UTC', profile: 'interactive-v1' }}
      chart={{
        key: 'titer',
        metricName: 'Titer',
        metricLabel: 'Titer (g/L)',
        unit: 'g/L',
        frame: 'run_relative',
        anchorEventType: null,
        xAxisLabel: 'Time',
        xDomain: [0, 10],
        xMode: 'relative',
        clockOriginMs: null,
        eventBands: [],
        phaseBands: [],
        series: [
          {
            runId: 'run',
            seriesId: 'titer',
            name: 'Vessel A',
            slot: 0,
            dash: 0,
            condition: null,
            gapSpans: [],
            flaggedPoints: [],
            points: [
              [0, 1],
              [2, null],
              [5, 7],
              [8, null],
              [10, 9],
            ],
          },
        ],
      }}
    />
  );
  await finishRendering();
  liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });
  const { csv } = await download('Export figure');
  expect(csv.match(/,5,7,/g)).toHaveLength(1);
  expect(csv).not.toContain(',0,1,');
  expect(csv).not.toContain(',10,9,');
});

it('downloads both panels, the log omission and a readable light event label from dark mode', async () => {
  const style = document.createElement('style');
  style.textContent =
    ':root { --event: #eeffee; --card: #040404; } .chart-light { --event: #571025; --card: #ffffff; }';
  document.head.appendChild(style);
  try {
    render(
      <FigureGrid count={2} name="Culture">
        {['DO', 'Glucose'].map((name, index) => (
          <MetricPanel
            key={name}
            figureIndex={index}
            groupId="panels"
            cursorHours={null}
            footnote=""
            chart={{
              unit: 'g/L',
              metricName: name,
              points: [
                [0, -1],
                [2, 1],
                [4, 2],
              ],
              flaggedPoints: [],
              xMode: 'relative',
              xDomain: [0, 4],
              clockOriginMs: null,
              productionBand: { from: 1, to: 3 },
              gapSpans: [{ from: 2, to: 4 }],
              events: [{ hours: 2, label: 'Feed' }],
              yScale: index ? 'linear' : 'log',
            }}
          />
        ))}
      </FigureGrid>
    );
    const { svg, xml, csv } = await download('Export grid');
    expect(svg).toContain('>Glucose · g/L</text>');
    expect(svg).toContain('>1 nonpositive point not drawn on the log axis</text>');
    expect(csv).toContain('1 nonpositive point not drawn on the log axis');
    expect(csv).toContain('Production phase,interval');
    expect(csv).toContain('Data gap,interval');
    expect(
      Array.from(xml.querySelectorAll('text'))
        .find((t) => t.textContent === 'Feed')
        ?.getAttribute('fill')
    ).toBe('#571025');
  } finally {
    style.remove();
  }
});
