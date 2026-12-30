import { act } from '@testing-library/react';
import { beforeEach } from 'vitest';

type Option = Record<string, unknown>;
type Handler = (event?: unknown) => void;
type ZoomWindow = { start?: number; end?: number };

// A decodable file: the export writes its provenance into the PNG chunks.
const BLANK_PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';

function toArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [value];
}

// Entries are copied so an action never writes into the option object a component memoised.
function normalize(option: Option): Option {
  return Object.fromEntries(
    Object.entries(option).map(([key, value]) => [
      key,
      value !== null && typeof value === 'object'
        ? toArray(value).map((entry) =>
            entry !== null && typeof entry === 'object' ? { ...entry } : entry
          )
        : value,
    ])
  );
}

/** An ECharts instance as far as `echarts-for-react` and the chart components use one. */
export class ChartDouble {
  group = '';
  rasterized = false;
  private option: Option = {};
  private disposed = false;
  private readonly handlers = new Map<string, Set<Handler>>();

  setOption(option: Option, opts?: boolean | { notMerge?: boolean }) {
    const notMerge = opts === true || (typeof opts === 'object' && opts.notMerge === true);
    this.option = notMerge ? normalize(option) : { ...this.option, ...normalize(option) };
  }

  getOption(): Option {
    return this.option;
  }

  series(name: string): Option | undefined {
    return (this.option.series as Option[] | undefined)?.find((entry) => entry.name === name);
  }

  zoomWindow(): ZoomWindow | undefined {
    return (this.option.dataZoom as ZoomWindow[] | undefined)?.[0];
  }

  dispatchAction(action: { type: string } & ZoomWindow) {
    if (action.type !== 'dataZoom') return;
    for (const zoom of (this.option.dataZoom as ZoomWindow[] | undefined) ?? []) {
      zoom.start = action.start;
      zoom.end = action.end;
    }
  }

  on(name: string, handler: Handler) {
    const set = this.handlers.get(name) ?? new Set();
    set.add(handler);
    this.handlers.set(name, set);
  }

  off(name: string, handler?: Handler) {
    if (handler) this.handlers.get(name)?.delete(handler);
    else this.handlers.delete(name);
  }

  trigger(name: string) {
    for (const handler of this.handlers.get(name) ?? []) handler();
  }

  isDisposed() {
    return this.disposed;
  }

  dispose() {
    this.disposed = true;
  }

  getDataURL() {
    this.rasterized = true;
    return BLANK_PNG;
  }

  resize() {}
  showLoading() {}
  hideLoading() {}
  convertToPixel() {
    return 0;
  }
  convertFromPixel() {
    return 0;
  }
  containPixel() {
    return false;
  }
}

const charts = { created: [] as ChartDouble[] };
const byElement = new Map<Element, ChartDouble>();

/** Stands in for the `echarts/core` module: `vi.mock('echarts/core', ...)` returns it. */
export const echartsCore = {
  use() {},
  connect() {},
  init(element: Element): ChartDouble {
    const chart = new ChartDouble();
    charts.created.push(chart);
    byElement.set(element, chart);
    return chart;
  },
  getInstanceByDom(element: Element): ChartDouble | undefined {
    return byElement.get(element);
  },
  dispose(element: Element) {
    byElement.get(element)?.dispose();
    byElement.delete(element);
  },
};

/** The live chart: the last one created and not disposed. */
export function liveChart(): ChartDouble {
  const live = charts.created.filter((chart) => !chart.isDisposed()).at(-1);
  if (!live) throw new Error('No live chart');
  return live;
}

/** The last chart drawn to an image. */
export function rasterizedChart(): ChartDouble {
  const chart = charts.created.filter(({ rasterized }) => rasterized).at(-1);
  if (!chart) throw new Error('No chart was drawn to an image');
  return chart;
}

/** Fires `finished` on every live chart, as ECharts does after its first frame, and lets the
 * wrapper's asynchronous readiness settle. */
export async function finishRendering() {
  await act(async () => {
    for (const chart of charts.created.filter((entry) => !entry.isDisposed())) {
      chart.trigger('finished');
    }
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

beforeEach(() => {
  charts.created = [];
  byElement.clear();
});
