/**
 * How wide a metric column has to be to say what it is.
 *
 * The spec gives two worked examples — `Titer g/L · last` at 96 and
 * `VCD 10⁶ cells/mL · max` at 164 — and they differ by 68px because the second one's unit
 * is four times longer. One fixed width cannot serve both: at 120 the short header wastes
 * a quarter of its column and the long one wraps its name, unit and aggregation onto three
 * lines, which is what pushed the 46px header row to 73 (#570). So the width comes from
 * the header's own text, inside the band the spec's two examples describe.
 */

/** The spec's `Titer g/L · last`. No metric column is ever narrower. */
export const MIN_METRIC_COLUMN_WIDTH = 96;

/** The spec's `VCD 10⁶ cells/mL · max`. Past this the name truncates instead. */
export const MAX_METRIC_COLUMN_WIDTH = 164;

/** `px-2.5` on either side of the header cell. */
const HEADER_PADDING = 20;

/** The sort glyph and the gap before it, reserved whether or not the column is sorted. */
const SORT_SLOT = 18;

/** Between the name and the mono unit beside it. */
const UNIT_GAP = 4;

/** The table's 4px base grid; a column width is a multiple of it. */
const GRID = 4;

/**
 * Advances for the two fonts, for the environments with no canvas — the server, and the
 * test DOM. Half the em is the usual rule of thumb for a proportional sans, and the name
 * it sizes is the half that truncates anyway; JetBrains Mono is 0.6em, so 7.2 at 12px is
 * exact for the unit, which is the half that actually drives the width.
 */
const FALLBACK_NAME_ADVANCE = 6;
const FALLBACK_UNIT_ADVANCE = 7.2;

interface MetricHeaderParts {
  /** The metric's short name — the header's first line. */
  name: string;
  /** The unit, already formatted as a symbol, or nothing when the metric has none. */
  unit?: string;
  /** `last`, `max`, … — the header's second line. */
  aggregation: string;
}

interface MetricColumnWidthOptions {
  /**
   * Measure the header's text off a canvas, rather than sizing it by character advance.
   *
   * Off by default — on the server, and on the client until the page's fonts have loaded:
   * a canvas measures whichever face is drawing at the time, and a width read off the
   * fallback face before the web font arrived would be cached for the session. Off, the
   * width is the same arithmetic the server did, so a column hydrates at the width it was
   * served at and only moves once the browser can measure the real face.
   */
  measure?: boolean;
}

let context: CanvasRenderingContext2D | null | undefined;

/**
 * A 2d context to measure with, or `null` where there is none.
 *
 * Cached because `measureText` is cheap and creating the canvas is not, and this runs once
 * per column per render of the column model.
 */
function measuringContext(): CanvasRenderingContext2D | null {
  if (context !== undefined) return context;
  if (typeof document === 'undefined') {
    context = null;
    return context;
  }
  context = document.createElement('canvas').getContext('2d');
  return context;
}

/** The families the header actually renders in, read off the document rather than named. */
function fontFamilies(): { name: string; unit: string } | null {
  if (typeof document === 'undefined' || !document.body) return null;
  const name = getComputedStyle(document.body).fontFamily;
  const unit = getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim();
  if (!name) return null;
  return { name, unit: unit || 'monospace' };
}

const widths = new Map<string, number>();

/**
 * Forget every measured width. For when the faces have changed under the cache — the
 * page's fonts finishing loading is the case that matters.
 */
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

/**
 * The width the spec's column table would have given this header.
 *
 * The longer of the two header lines, plus the padding and the sort glyph the cell always
 * reserves, rounded up to the grid and held inside the spec's band. The remove control is
 * not counted: it is revealed over the cell's right edge on hover and focus, the way the
 * row actions are, so it costs the column no width it would otherwise spend on the unit.
 */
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
