import { GraphicComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { LabelLayout } from 'echarts/features';
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers';
import { lightChartTheme } from '@/lib/chart-theme';
import { downloadFile } from '@/lib/download';
import { sanitizeCsvCell } from '@/lib/run-export';
import { pngWithProvenance, type ScientificProvenance } from './chart-export-provenance';
import { type ChartWindow, dataZoomWindow } from './chart-window';

echarts.use([GraphicComponent, LabelLayout, CanvasRenderer, SVGRenderer]);

interface FigurePanel {
  title: string;
  notes?: readonly string[];
  option: object;
  provenance?: ScientificProvenance;
  legend?: readonly { label: string; color: string; symbol?: string; dash?: number[] }[];
}
export interface FigureSource {
  name: string;
  panels: FigurePanel[];
}

type Fields = Record<string, unknown>;
interface Layer {
  decoration?: boolean;
  figureLabel?: string;
  type: string;
  name?: string;
  data?: unknown[];
  symbol?: string;
  symbolRotate?: number;
  itemStyle?: { color?: string; opacity?: number; borderColor?: string };
  lineStyle?: { opacity?: number; width?: number; color?: string; type?: string | number[] };
  yAxisIndex?: number;
  markArea?: { data: unknown[] };
  markLine?: { data: unknown[] };
}
interface Option extends Fields {
  series: Layer[];
  grid?: Fields | Fields[];
  xAxis?: Fields | Fields[];
  yAxis?: Fields | Fields[];
  color?: string | string[];
  graphic?: Fields | Fields[];
  dataZoom?: Fields[];
}

function list<T>(value: T | T[] | undefined): T[] {
  return value === undefined ? [] : Array.isArray(value) ? value : [value];
}

function position(axis: Fields | undefined, value: unknown) {
  return Array.isArray(axis?.data) && typeof value === 'number'
    ? (axis.data[value] ?? value)
    : value;
}

function figureCsv(panels: FigurePanel[]) {
  const rows = ['Panel,Series,Layer,X axis,Y axis,X,Y,Upper or third value,End X,Note'];
  function add(...cells: unknown[]) {
    rows.push(
      cells
        .map((v) => (typeof v === 'number' ? String(v) : sanitizeCsvCell(String(v ?? ''))))
        .join(',')
    );
  }
  for (const panel of panels) {
    const option = panel.option as Option;
    const xAxis = list(option.xAxis)[0];
    const zoom = option.dataZoom?.[0];
    const domain: ChartWindow = [Number(xAxis?.min), Number(xAxis?.max)];
    const range = (zoom && dataZoomWindow(zoom, domain)) || domain;
    const inside = (x: unknown) => typeof x !== 'number' || !(x < range[0] || x > range[1]);
    for (const series of option.series) {
      if (series.decoration) continue;
      const yAxis = list(option.yAxis)[series.yAxisIndex ?? 0];
      const annotation = series.figureLabel;
      const name = annotation ?? series.name ?? panel.title;
      const prefix = (layer: string, label = name) => [
        panel.title,
        label,
        layer,
        xAxis?.name,
        yAxis?.name,
      ];
      for (const entry of series.data ?? []) {
        const item = entry && typeof entry === 'object' && 'value' in entry ? entry : null;
        const value = item ? item.value : entry;
        const note = item && 'name' in item ? item.name : undefined;
        const [x, y, z] = Array.isArray(value) ? value : [null, value];
        if (
          !inside(x) ||
          (annotation && series.markLine?.data.some((mark) => (mark as Fields).xAxis === x))
        )
          continue;
        add(
          ...prefix(annotation ? 'event' : series.type),
          position(xAxis, x),
          position(yAxis, y),
          z,
          undefined,
          note
        );
      }
      for (const mark of [...(series.markArea?.data ?? []), ...(series.markLine?.data ?? [])]) {
        const [a, b] = (Array.isArray(mark) ? mark : [mark]) as {
          name?: string;
          xAxis?: number;
          yAxis?: number;
          coord?: number[];
        }[];
        const x = a.xAxis ?? a.coord?.[0];
        const end = b?.xAxis ?? b?.coord?.[0];
        if (x !== undefined && ((end ?? x) < range[0] || x > range[1])) continue;
        const left = x !== undefined && x < range[0] ? range[0] : x;
        const right = end !== undefined && end > range[1] ? range[1] : end;
        add(
          ...prefix(
            b ? 'interval' : annotation ? 'event' : 'reference',
            annotation && b ? a.name : name
          ),
          position(xAxis, left),
          a.yAxis ?? a.coord?.[1],
          b?.coord?.[1],
          position(xAxis, right),
          a.name
        );
      }
    }
    for (const note of panel.notes ?? [])
      add(panel.title, '', 'note', '', '', '', '', '', '', note);
  }
  return rows.join('\r\n');
}

const caption = '12px sans-serif';
function measure(text: string, font: string) {
  return echarts.format.getTextRect(text, font).width;
}
function wrap(text: string, width: number, font: string) {
  const lines: string[] = [];
  for (const paragraph of text.split('\n')) {
    let line = '';
    for (const char of paragraph) {
      if (line && measure(line + char, font) > width) {
        lines.push(line);
        line = '';
      }
      line += char;
    }
    lines.push(line);
  }
  return lines;
}

interface KeyStyle {
  color: string;
  dash?: number[];
  symbol?: string;
  opacity?: number;
  width?: number;
  hollow?: boolean;
  rotation?: number;
}

function layout(panel: FigurePanel, width: number) {
  const light = lightChartTheme();
  const option: Option = { ...(panel.option as Option) };
  delete option.media;
  delete option.legend;
  delete option.toolbox;
  if (option.dataZoom) option.dataZoom = option.dataZoom.filter((z) => z.type !== 'slider');
  const graphic: Fields[] = [...list(option.graphic)];
  const label = (text: string, left: number, top: number, font: string) => {
    graphic.push({ type: 'text', left, top, style: { text, font, fill: light.foreground } });
  };
  let top = 12;
  const heading = 'bold 15px sans-serif';
  for (const line of wrap(panel.title, width - 32, heading)) {
    label(line, 14, top, heading);
    top += 20;
  }
  const legend = new Map<string, KeyStyle>();
  const keys = new Map<string, string>();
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
      const hollow = series.itemStyle?.color === 'transparent';
      const color =
        series.lineStyle?.color ??
        (hollow ? series.itemStyle?.borderColor : series.itemStyle?.color) ??
        list(option.color)[i] ??
        light.series[i % light.series.length];
      const dash = series.lineStyle?.type;
      if (series.type === 'line' && series.symbol !== 'none')
        keys.set(series.name, `[${keys.size + 1}]`);
      legend.set(series.name, {
        color,
        hollow,
        rotation: series.symbolRotate,
        opacity: series.lineStyle?.opacity ?? series.itemStyle?.opacity,
        width: series.lineStyle?.width,
        symbol: series.type === 'scatter' ? (series.symbol ?? 'circle') : 'line',
        dash: Array.isArray(dash) ? dash : dash === 'dashed' ? [5, 3] : undefined,
      });
    });
  }
  if (keys.size < 2) keys.clear();
  if (keys.size) {
    option.series = option.series.map((series) => {
      const key = series.name && keys.get(series.name);
      if (series.type !== 'line' || !key) return series;
      return {
        ...series,
        endLabel: {
          show: true,
          formatter: key,
          color: light.foreground,
          fontSize: 11,
          distance: 4,
          backgroundColor: 'white',
        },
        labelLayout: { moveOverlap: 'shiftY' },
      };
    });
    option.yAxis = list(option.yAxis).map((axis, index) =>
      axis.position === 'right' || (!axis.position && index === 1)
        ? { ...axis, offset: Number(axis.offset ?? 0) + 28 }
        : axis
    );
  }
  let left = 14;
  for (const [
    seriesName,
    { color, dash, symbol, rotation, hollow, opacity, width: thickness },
  ] of legend) {
    const name = keys.has(seriesName) ? `${keys.get(seriesName)} ${seriesName}` : seriesName;
    const span = Math.min(width - 28, 44 + measure(name, caption));
    if (left !== 14 && left + span > width - 12) {
      left = 14;
      top += 19;
    }
    const x = left + 10;
    const y = top + 7;
    if (symbol && symbol !== 'line') {
      const style = {
        stroke: color,
        lineWidth: 1.5,
        opacity,
        fill: hollow || symbol === 'hollow' ? 'none' : color,
      };
      if (symbol === 'rect' || symbol === 'roundRect') {
        graphic.push({
          type: 'rect',
          shape: { x: x - 5, y: y - 5, width: 10, height: 10, r: symbol === 'roundRect' ? 3 : 0 },
          style,
        });
      } else if (symbol === 'pin') {
        graphic.push({
          type: 'polygon',
          shape: {
            points: [
              [x - 5, y - 1],
              [x - 3, y - 5],
              [x + 3, y - 5],
              [x + 5, y - 1],
              [x, y + 7],
            ],
          },
          style,
        });
      } else if (symbol === 'triangle') {
        const d = rotation === 180 ? -5 : 5;
        graphic.push({
          type: 'polygon',
          shape: {
            points: [
              [x - 5, y + d],
              [x + 5, y + d],
              [x, y - d],
            ],
          },
          style,
        });
      } else if (symbol === 'diamond' || symbol === 'center') {
        graphic.push({
          type: 'polygon',
          shape: {
            points: [
              [x - 6, y],
              [x, y - 6],
              [x + 6, y],
              [x, y + 6],
            ],
          },
          style,
        });
      } else graphic.push({ type: 'circle', shape: { cx: x, cy: y, r: 5 }, style });
    } else
      graphic.push({
        type: 'line',
        shape: { x1: left, x2: left + 20, y1: y, y2: y },
        style: { stroke: color, lineWidth: thickness ?? 2, lineDash: dash, opacity },
      });
    const lines = wrap(name, width - 60, caption);
    for (const [i, line] of lines.entries()) label(line, left + 26, top + i * 17, caption);
    top += (lines.length - 1) * 17;
    left += span;
  }
  if (legend.size) top += 20;
  const notes = (panel.notes ?? []).flatMap((note) => wrap(note, width - 32, caption));
  const footer = notes.length * 17;
  const grid = list(option.grid).map((g) => ({
    ...g,
    ...(keys.size && { right: (Number(g.right) || 0) + 28 }),
    top: top + Math.max(32, Number(g.top) || 0),
    bottom: Math.max(48, Number(g.bottom) || 0) + footer,
  }));
  const height = Math.round(Math.max(270, width * 0.48)) + top + footer;
  notes.forEach((text, index) =>
    graphic.push({
      type: 'text',
      left: 14,
      bottom: 8 + (notes.length - 1 - index) * 17,
      style: { text, font: caption, fill: light.foreground },
    })
  );
  return {
    width,
    height,
    option: { ...option, animation: false, backgroundColor: 'white', graphic, grid },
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
    const context = canvas.getContext('2d');
    if (!context || context.isContextLost?.()) throw new RangeError('Image too large');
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
      if (vector) {
        // ECharts' string renderer leaves quoted font families unescaped inside XML attributes.
        const element = chart.getDom().querySelector('svg')!;
        svg.push(
          `<g transform="translate(${x} ${y})">${new XMLSerializer().serializeToString(element)}</g>`
        );
      } else if (panels.length === 1)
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
  if (!png) png = canvas.toDataURL();
  if (!png.startsWith('data:image/png;base64,iVBORw0KGgo') || png.length < 90)
    throw new RangeError('Image too large');
  return pngWithProvenance(png, metadata, dpi);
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
