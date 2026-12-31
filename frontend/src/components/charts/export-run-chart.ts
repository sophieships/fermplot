import { GraphicComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers';
import { lightChartTheme, readChartTheme } from '@/lib/chart-theme';
import { downloadFile } from '@/lib/download';
import { sanitizeCsvCell } from '@/lib/run-export';
import { pngWithProvenance } from './chart-export-provenance';
import type { FigurePanel, FigureSource } from './figure-menu';

echarts.use([GraphicComponent, CanvasRenderer, SVGRenderer]);

type Fields = Record<string, unknown>;
interface Layer {
  type: string;
  name?: string;
  data?: unknown[];
  symbol?: string;
  itemStyle?: { color?: string; borderColor?: string };
  lineStyle?: { color?: string; type?: string | number[] };
  yAxisIndex?: number;
  markArea?: { data: unknown[] };
  markLine?: { data: unknown[] };
}
interface Option {
  series: Layer[];
  grid?: Fields | Fields[];
  xAxis?: Fields | Fields[];
  yAxis?: Fields | Fields[];
  color?: string | string[];
  graphic?: Fields | Fields[];
  dataZoom?: Fields[];
  media?: unknown;
  legend?: unknown;
  toolbox?: unknown;
}

function list<T>(value: T | T[] | undefined): T[] {
  return value === undefined ? [] : Array.isArray(value) ? value : [value];
}

function figureCsv(panels: FigurePanel[]) {
  const rows = ['Panel,Series,Layer,X axis,Y axis,X,Y,Upper or third value,Details'];
  for (const panel of panels) {
    const option = panel.option as Option;
    for (const series of option.series) {
      const prefix = [
        panel.title,
        series.name,
        series.type,
        list(option.xAxis)[0]?.name,
        list(option.yAxis)[series.yAxisIndex ?? 0]?.name,
      ];
      for (const entry of series.data ?? []) {
        const value = entry && typeof entry === 'object' && 'value' in entry ? entry.value : entry;
        const [x, y, z] = Array.isArray(value) ? value : [null, value];
        rows.push(
          [...prefix, x, y, z, JSON.stringify(entry)]
            .map((v) => sanitizeCsvCell(String(v ?? '')))
            .join(',')
        );
      }
      for (const mark of [...(series.markArea?.data ?? []), ...(series.markLine?.data ?? [])]) {
        rows.push(
          [...prefix, null, null, null, JSON.stringify(mark)]
            .map((v) => sanitizeCsvCell(String(v ?? '')))
            .join(',')
        );
      }
    }
  }
  return rows.join('\r\n');
}

function lightStyles(value: unknown, colors: Map<string, string>): unknown {
  if (Array.isArray(value)) return value.map((item) => lightStyles(item, colors));
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => {
      if (key === 'data') return [key, item];
      if (typeof item === 'string' && /color|fill|stroke/i.test(key))
        return [key, colors.get(item) ?? item];
      return [key, lightStyles(item, colors)];
    })
  );
}

function layout(panel: FigurePanel, width: number) {
  const current = readChartTheme();
  const light = lightChartTheme();
  const keys = ['foreground', 'mutedForeground', 'axis', 'grid', 'border', 'card'] as const;
  const colors = new Map(keys.map((key) => [current[key], light[key]]));
  const option = lightStyles(panel.option, colors) as Option;
  delete option.media;
  delete option.legend;
  delete option.toolbox;
  if (option.dataZoom) option.dataZoom = option.dataZoom.filter((z) => z.type !== 'slider');
  const graphic: Fields[] = [...list(option.graphic)];
  const label = (text: string, left: number, top: number, font: string) => {
    graphic.push({ type: 'text', left, top, style: { text, font, fill: light.foreground } });
  };
  const lineLength = Math.floor((width - 32) / 9);
  let top = 12;
  for (let i = 0; i < panel.title.length; i += lineLength) {
    label(panel.title.slice(i, i + lineLength), 14, top, 'bold 15px sans-serif');
    top += 20;
  }
  const legend = new Map<string, { color: string; dash?: number[]; symbol?: string }>();
  for (const entry of panel.legend ?? []) legend.set(entry.label, entry);
  if (!panel.legend?.length) {
    option.series.forEach((series, i) => {
      if (
        !series.name ||
        !series.data?.length ||
        legend.has(series.name) ||
        series.type === 'custom'
      )
        return;
      const color =
        series.lineStyle?.color ??
        (series.itemStyle?.color === 'transparent'
          ? series.itemStyle.borderColor
          : series.itemStyle?.color) ??
        list(option.color)[i] ??
        current.series[i % current.series.length];
      const dash = series.lineStyle?.type;
      legend.set(series.name, {
        color,
        symbol: series.type === 'scatter' ? (series.symbol ?? 'circle') : 'line',
        dash: Array.isArray(dash) ? dash : dash === 'dashed' ? [5, 3] : undefined,
      });
    });
  }
  let left = 14;
  for (const [name, { color, dash, symbol }] of legend) {
    const span = Math.min(width - 28, 44 + name.length * 7.5);
    if (left + span > width - 12) {
      left = 14;
      top += 19;
    }
    if (symbol && symbol !== 'line') {
      const marker =
        symbol === 'diamond' || symbol === 'center'
          ? '◆'
          : symbol === 'triangle'
            ? '▲'
            : symbol === 'rect'
              ? '■'
              : symbol === 'hollow'
                ? '○'
                : '●';
      graphic.push({
        type: 'text',
        left: left + 5,
        top,
        style: { text: marker, fill: color, font: '13px sans-serif' },
      });
    } else
      graphic.push({
        type: 'line',
        shape: { x1: left, x2: left + 20, y1: top + 7, y2: top + 7 },
        style: { stroke: color, lineWidth: 2, lineDash: dash },
      });
    const chars = Math.floor((width - 64) / 7.5);
    for (let i = 0; i < name.length; i += chars) {
      if (i > 0) top += 17;
      label(name.slice(i, i + chars), left + 26, top, '12px sans-serif');
    }
    left += span;
  }
  if (legend.size) top += 20;
  const grid = list(option.grid).map((g) => ({
    ...g,
    top: top + Math.max(32, Number(g.top) || 0),
    bottom: Math.max(48, Number(g.bottom) || 0),
  }));
  const height = Math.round(Math.max(270, width * 0.48)) + top;
  return {
    width,
    height,
    option: {
      ...option,
      animation: false,
      backgroundColor: 'white',
      graphic,
      grid,
    },
  };
}

function render(source: FigureSource, mm: number, dpi: number, vector: boolean, metadata: object) {
  const columns =
    source.panels.length === 1 || mm < 100 ? 1 : mm > 200 && source.panels.length >= 3 ? 3 : 2;
  const width = mm < 100 ? 370 : mm < 200 ? 780 : 1260;
  const panels = source.panels.map((panel) => layout(panel, width / columns));
  const rowHeights: number[] = [];
  for (let i = 0; i < panels.length; i += columns)
    rowHeights.push(Math.max(...panels.slice(i, i + columns).map((p) => p.height)));
  const height = rowHeights.reduce((a, b) => a + b, 0);
  const pixels = Math.round((mm * dpi) / 25.4);
  const ratio = pixels / width;
  const canvas = document.createElement('canvas');
  const svg: string[] = [];
  if (!vector && (height * ratio > 32767 || pixels * height * ratio > 64_000_000))
    throw new RangeError('Image too large');
  if (!vector && panels.length > 1) {
    canvas.width = pixels;
    canvas.height = Math.round(height * ratio);
    const context = canvas.getContext('2d')!;
    context.fillStyle = 'white';
    context.fillRect(0, 0, canvas.width, canvas.height);
  }
  let png = '';
  let y = 0;
  panels.forEach((panel, index) => {
    const x = (index % columns) * panel.width;
    const row = Math.floor(index / columns);
    const chart = echarts.init(document.createElement('div'), undefined, {
      renderer: vector ? 'svg' : 'canvas',
      width: panel.width,
      height: rowHeights[row],
      devicePixelRatio: 1,
    });
    try {
      chart.setOption(panel.option);
      if (vector) svg.push(`<g transform="translate(${x} ${y})">${chart.renderToSVGString()}</g>`);
      else if (panels.length === 1)
        png = chart.getDataURL({ type: 'png', pixelRatio: ratio, backgroundColor: 'white' });
      else
        canvas
          .getContext('2d')!
          .drawImage(
            chart.renderToCanvas({ pixelRatio: ratio, backgroundColor: 'white' }),
            Math.round(x * ratio),
            Math.round(y * ratio)
          );
    } finally {
      chart.dispose();
    }
    if (index % columns === columns - 1) y += rowHeights[row];
  });
  if (vector) {
    const text = JSON.stringify(metadata)
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;');
    return new Blob(
      [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${mm}mm" height="${(mm * height) / width}mm" viewBox="0 0 ${width} ${height}"><metadata>${text}</metadata><rect width="100%" height="100%" fill="white"/>${svg.join('')}</svg>`,
      ],
      { type: 'image/svg+xml' }
    );
  }
  return pngWithProvenance(png || canvas.toDataURL(), metadata, dpi);
}

export async function exportFigure(
  source: FigureSource,
  mm: number,
  dpi: number,
  format: 'png' | 'svg' | 'copy' | 'zip'
): Promise<Blob> {
  const slug =
    source.name
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 120) || 'figure';
  const name = `${slug}-${new Date().toISOString().slice(0, 10)}`;
  const csv = figureCsv(source.panels);
  const metadata = {
    ...(source.panels.length === 1 ? source.panels[0].provenance : undefined),
    panels: source.panels.map(({ title, provenance }) => ({ title, provenance })),
    csv,
  };
  let image = render(source, mm, dpi, format === 'svg', metadata);
  if (format === 'copy') return image;
  if (format === 'zip') {
    const { zipSync, strToU8 } = await import('fflate');
    const svg = render(source, mm, dpi, true, metadata);
    const zip = zipSync({
      [`${name}.png`]: new Uint8Array(await image.arrayBuffer()),
      [`${name}.svg`]: new Uint8Array(await svg.arrayBuffer()),
      [`${name}.csv`]: strToU8(csv),
    });
    image = new Blob([new Uint8Array(zip)], { type: 'application/zip' });
  }
  downloadFile(image, `${name}.${format}`);
  return image;
}
