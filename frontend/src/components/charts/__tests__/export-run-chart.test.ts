// @vitest-environment happy-dom
import { HeatmapChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { strFromU8, unzipSync } from 'fflate';
import { afterEach, expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import { exportFigure } from '../export-run-chart';
import { visibleOption } from '../figure-menu';
import { censoredAssaySeries, flaggedPointSeries } from '../flagged-markers';
import { buildMetricPanelOption } from '../metric-panel-option';

vi.mock('echarts/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('echarts/core')>();
  return { ...actual, init: vi.fn(actual.init) };
});

const png =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';

echarts.use([
  DataZoomComponent,
  TooltipComponent,
  HeatmapChart,
  LineChart,
  ScatterChart,
  GridComponent,
  LegendComponent,
  VisualMapComponent,
  MarkLineComponent,
  MarkAreaComponent,
]);

const panel = {
  title: 'Glucose <feed>',
  option: buildMetricPanelOption({
    theme: { ...UNSTYLED_CHART_THEME, mono: '"JetBrains Mono", monospace' },
    metricName: '=Glucose',
    unit: 'g/L',
    points: [
      [0, 4],
      [3, 6],
      [6, 8],
    ],
    flaggedPoints: [{ hours: 3, value: 6, quality: 'suspect' }],
    events: [],
    productionBand: null,
    xDomain: [0, 6],
    xMode: 'relative',
    clockOriginMs: null,
    yScale: 'log',
  }),
  provenance: {
    input_revisions: [{ run_id: 'run-7', data_revision: '9007199254740993' }],
    catalog_fingerprint: 'a'.repeat(64),
  },
};
const source = { name: 'Run 7 / Glucose', panels: [panel] };
afterEach(() => vi.restoreAllMocks());

it('exports a vector grid with both titles, units, legend and underlying readings', async () => {
  const downloads = captureDownloads();
  const svg = await exportFigure(
    { ...source, panels: [panel, { ...panel, title: 'Second panel' }] },
    180,
    300,
    'svg'
  );
  expect(downloads[0].filename).toMatch(/^run-7-glucose-.*\.svg$/);
  const content = await svg.text();
  expect(content).toContain('>Second panel</text>');
  const xml = new DOMParser().parseFromString(content, 'image/svg+xml');
  expect(xml.documentElement.getAttribute('width')).toBe('180mm');
  expect(xml.querySelectorAll('path').length).toBeGreaterThan(2);
  expect(Array.from(xml.querySelectorAll('text'), (e) => e.getAttribute('style'))).toContainEqual(
    expect.stringContaining('"JetBrains Mono"')
  );
  const labels = Array.from(xml.querySelectorAll('text'), (e) => e.textContent);
  expect(labels).toContain('=Glucose (suspect)');
  expect(labels).toEqual(expect.arrayContaining(['Glucose <feed>', 'g/L', '=Glucose']));
  expect(xml.querySelector('metadata')?.textContent).toContain('9007199254740993');
  expect(xml.querySelector('metadata')?.textContent).toContain('3,6');
});

it('packages the spreadsheet-safe data with both image formats', async () => {
  const downloads = captureDownloads();
  const { init: original } = await vi.importActual<typeof import('echarts/core')>('echarts/core');
  const charts: echarts.EChartsType[] = [];
  vi.mocked(echarts.init).mockImplementation((element, theme, opts) => {
    const instance = original(element, theme, { ...opts, renderer: 'svg' });
    charts.push(instance);
    vi.spyOn(instance, 'getDataURL').mockReturnValue(png);
    return instance;
  });
  const zip = await exportFigure(source, 85, 300, 'zip');
  expect(downloads[0].filename).toMatch(/\.zip$/);
  const files = unzipSync(new Uint8Array(await zip.arrayBuffer()));
  const file = (ext: string) => files[Object.keys(files).find((name) => name.endsWith(ext))!];
  expect(strFromU8(file('.csv'))).toContain("'=Glucose,line,Elapsed hours,g/L,3,6");
  expect(strFromU8(file('.svg'))).toContain('85mm');
  const raster = file('.png');
  expect(new DataView(raster.buffer, raster.byteOffset).getUint32(41)).toBe(11811);
  expect(new TextDecoder().decode(raster)).toContain('9007199254740993');
  expect(charts.every((chart) => chart.isDisposed())).toBe(true);
});

async function vector(option: object) {
  captureDownloads();
  const svg = await exportFigure(
    { ...source, panels: [{ ...panel, option, notes: ['2 of 4 runs'] }] },
    85,
    300,
    'svg'
  );
  const xml = new DOMParser().parseFromString(await svg.text(), 'image/svg+xml');
  return { csv: JSON.parse(xml.querySelector('metadata')!.textContent!).csv as string, xml };
}

it('limits points and event bands to the visible portion and records the note in both places', async () => {
  const { csv, xml } = await vector({
    ...panel.option,
    dataZoom: [{ type: 'inside', start: 25, end: 75 }],
    series: [
      ...(Array.isArray(panel.option.series) ? panel.option.series : [panel.option.series]),
      {
        type: 'line',
        name: 'Feed',
        data: [],
        markArea: { data: [[{ xAxis: 0, itemStyle: { color: 'blue' } }, { xAxis: 3 }]] },
      },
    ],
  });
  expect(csv).toContain(',3,6,');
  expect(csv).not.toContain(',0,4,');
  expect(csv).not.toContain(',6,8,');
  expect(csv).toContain(',1.5,,,3,');
  expect(csv).not.toContain('itemStyle');
  expect(csv).toContain('2 of 4 runs');
  expect(Array.from(xml.querySelectorAll('text'), (e) => e.textContent)).toContain('2 of 4 runs');
});

it('uses heatmap factor levels in the data', async () => {
  const { csv } = await vector({
    grid: {},
    xAxis: { type: 'category', data: ['30'], name: 'Temperature' },
    yAxis: { type: 'category', data: ['6.5'], name: 'pH' },
    visualMap: { min: 0, max: 10 },
    series: [{ type: 'heatmap', data: [[0, 0, 7.1]] }],
  });
  expect(csv).toContain('Temperature,pH,30,6.5,7.1');
});

it('removes a hidden curve and all its quality and bound annotations', async () => {
  const chart = echarts.init(document.createElement('div'), undefined, {
    renderer: 'svg',
    width: 500,
    height: 300,
  });
  const option = {
    grid: {},
    legend: { data: ['Hidden', 'Visible'] },
    xAxis: { type: 'value' },
    yAxis: { type: 'value' },
    series: [
      { name: 'Visible', type: 'line', data: [[0, 1]] },
      { name: 'Hidden', type: 'line', data: [[0, 2]] },
      ...flaggedPointSeries('Hidden', [{ hours: 0, value: 2, quality: 'suspect' }], 'red', 'probe'),
      ...censoredAssaySeries('Hidden', [{ hours: 1, value: 3, censoring: 'left' }], 'red', 'probe'),
    ],
  };
  try {
    chart.setOption(option);
    chart.dispatchAction({ type: 'legendUnSelect', name: 'Hidden' });
    const { csv, xml } = await vector(visibleOption(option, chart));
    expect(csv).toContain('Visible');
    expect(csv).not.toContain('Hidden');
    expect(Array.from(xml.querySelectorAll('text'), (e) => e.textContent).join(' ')).not.toContain(
      'Hidden'
    );
  } finally {
    chart.dispose();
  }
});

it('refuses an empty browser raster without downloading a broken file', async () => {
  const downloads = captureDownloads();
  const { init } = await vi.importActual<typeof import('echarts/core')>('echarts/core');
  vi.mocked(echarts.init).mockImplementation((el, theme, opts) => {
    const chart = init(el, theme, { ...opts, renderer: 'svg' });
    vi.spyOn(chart, 'getDataURL').mockReturnValue('data:,');
    return chart;
  });
  await expect(exportFigure(source, 305, 300, 'png')).rejects.toThrow(RangeError);
  expect(downloads).toHaveLength(0);
});

it('draws faint members and open circle and downward triangle keys and wraps measured labels', async () => {
  const { xml } = await vector({
    grid: {},
    xAxis: { type: 'value' },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'line',
        name: 'Long member name '.repeat(5),
        data: [
          [0, 5],
          [1, 7],
        ],
        lineStyle: { color: 'red', width: 1, opacity: 0.32 },
      },
      ...flaggedPointSeries('Glucose', [{ hours: 1, value: 7, quality: 'suspect' }], 'blue'),
      ...censoredAssaySeries(
        '培養液の濃度'.repeat(10),
        [{ hours: 1, value: 4, censoring: 'left' }],
        'green'
      ),
    ],
  });
  const key = xml.querySelector('path[stroke="red"]:not([stroke-linejoin])');
  expect(key?.getAttribute('stroke-opacity')).toBe('0.32');
  const labels = Array.from(xml.querySelectorAll('text'), (e) => e.textContent);
  expect(labels.filter((t) => t?.includes('member')).length).toBeGreaterThan(1);
  expect(labels.filter((t) => t?.includes('培養液')).length).toBeGreaterThan(1);
  expect(xml.querySelector('path[stroke="blue"][fill="none"][d*="A"]')).not.toBeNull();
  const triangle = xml.querySelector('path[stroke="green"][fill="none"]:not([transform])');
  const coords = triangle
    ?.getAttribute('d')
    ?.match(/-?[\d.]+/g)
    ?.map(Number);
  expect(coords?.[5]).toBeGreaterThan(coords?.[1] ?? 0);
});
