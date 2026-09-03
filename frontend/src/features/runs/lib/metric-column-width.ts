// The width comes from the header's own text: one fixed width wrapped `VCD 10⁶ cells/mL ·
// max` onto three lines and pushed the 46px header row to 73 (#570).

export const MIN_METRIC_COLUMN_WIDTH = 96;

export const MAX_METRIC_COLUMN_WIDTH = 164;

const HEADER_PADDING = 20;

const SORT_SLOT = 18;

const UNIT_GAP = 4;

const GRID = 4;

// Fallback advances where there is no canvas (server, test DOM): 0.5em for the sans name,
// 0.6em (7.2 at 12px) for JetBrains Mono.
const FALLBACK_NAME_ADVANCE = 6;
const FALLBACK_UNIT_ADVANCE = 7.2;

interface MetricHeaderParts {
  name: string;
  unit?: string;
  aggregation: string;
}

interface MetricColumnWidthOptions {
  // Off by default: a canvas measures whichever face is drawing at the time, and a width read
  // off the fallback face before the web font arrived is cached for the session
  // (see `useFontGeneration`).
  measure?: boolean;
}

let context: CanvasRenderingContext2D | null | undefined;

function measuringContext(): CanvasRenderingContext2D | null {
  if (context !== undefined) return context;
  if (typeof document === 'undefined') {
    context = null;
    return context;
  }
  context = document.createElement('canvas').getContext('2d');
  return context;
}

function fontFamilies(): { name: string; unit: string } | null {
  if (typeof document === 'undefined' || !document.body) return null;
  const name = getComputedStyle(document.body).fontFamily;
  const unit = getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim();
  if (!name) return null;
  return { name, unit: unit || 'monospace' };
}

const widths = new Map<string, number>();

export function clearMetricColumnWidthCache(): void {
  widths.clear();
}

function textWidth(text: string, font: string, fallbackAdvance: number, measure: boolean): number {
  if (!text) return 0;
  if (!measure) return text.length * fallbackAdvance;
  const key = `${font}|${text}`;
  const cached = widths.get(key);
  if (cached !== undefined) return cached;
  const ctx = measuringContext();
  let width = text.length * fallbackAdvance;
  if (ctx) {
    ctx.font = font;
    width = ctx.measureText(text).width;
  }
  widths.set(key, width);
  return width;
}

export function metricColumnWidth(
  { name, unit, aggregation }: MetricHeaderParts,
  { measure = false }: MetricColumnWidthOptions = {}
): number {
  const families = measure ? fontFamilies() : null;
  const nameFont = families ? `500 12px ${families.name}` : '';
  const unitFont = families ? `400 12px ${families.unit}` : '';

  const firstLine =
    textWidth(name, nameFont, FALLBACK_NAME_ADVANCE, measure) +
    (unit ? UNIT_GAP + textWidth(unit, unitFont, FALLBACK_UNIT_ADVANCE, measure) : 0);
  const secondLine = textWidth(`· ${aggregation}`, nameFont, FALLBACK_NAME_ADVANCE, measure);

  const content = HEADER_PADDING + SORT_SLOT + Math.max(firstLine, secondLine);
  const onGrid = Math.ceil(content / GRID) * GRID;
  return Math.min(Math.max(onGrid, MIN_METRIC_COLUMN_WIDTH), MAX_METRIC_COLUMN_WIDTH);
}
