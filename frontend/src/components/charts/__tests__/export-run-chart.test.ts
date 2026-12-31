// @vitest-environment happy-dom
import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { strFromU8, unzipSync } from 'fflate';
import { afterEach, expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import { exportFigure } from '../export-run-chart';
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
  LineChart,
  ScatterChart,
  GridComponent,
  MarkLineComponent,
  MarkAreaComponent,
]);

const panel = {
  title: 'Glucose <feed>',
  option: buildMetricPanelOption({
    theme: UNSTYLED_CHART_THEME,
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
  const labels = Array.from(xml.querySelectorAll('text'), (e) => e.textContent);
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
