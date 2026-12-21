import { expect, type Page } from '@playwright/test';
import type { components } from '../src/lib/api/generated/openapi';

type Data = components['schemas']['RunDataResponse'];
export type Arm = 'reference' | 'self' | 'server' | 'render' | 'wrong' | 'warmup';
export const delay = Number(process.env.FERMPLOT_OPEN_RUN_DELAY_MS);

export function verifyData(data: Data, id: string, values: number[]) {
  expect(data).toMatchObject({
    run_id: id,
    data_revision: '1',
    series_representation: 'acquisition-v2',
    unified_time: [0, 1, 2, 3, 4],
    quality_exclusions: [],
    eligibility_exclusions: [],
    downsampled: false,
    variables: [
      {
        variable_name: 'product_concentration',
        unit: 'g/L',
        original_point_count: 5,
        times: [0, 1, 2, 3, 4],
        values,
        breaks: [],
      },
    ],
  });
}

async function instrument(page: Page, arm: Arm, path: string, swapped: Data) {
  await page.evaluate(
    ({ path, stall, replacement }) => {
      if (performance.getEntriesByType('resource').some((r) => new URL(r.name).pathname === path))
        throw new Error('Target data was already requested');
      performance.clearResourceTimings();
      document.addEventListener('click', () => performance.mark('row-click'), {
        once: true,
        capture: true,
      });
      const json = Response.prototype.json;
      Response.prototype.json = async function () {
        const result = await json.call(this);
        if (this.url && new URL(this.url).pathname === path) {
          performance.mark('data-decoded');
          if (replacement) result.variables[0].values = replacement;
        }
        return result;
      };

      const color = getComputedStyle(document.documentElement).getPropertyValue('--chart-1').trim();
      const stroke = CanvasRenderingContext2D.prototype.stroke;
      CanvasRenderingContext2D.prototype.stroke = function (path?: Path2D) {
        const curve =
          this.strokeStyle === color && this.canvas.closest('[data-testid="metric-panel"]');
        if (curve) {
          CanvasRenderingContext2D.prototype.stroke = stroke;
          performance.mark('drawing');
          // Block the real first paint even when the API returns immediately.
          const until = performance.now() + stall;
          while (performance.now() < until) {}
          performance.mark('resumed');
        }
        Reflect.apply(stroke, this, path ? [path] : []);
        if (curve) {
          performance.mark('curve');
          requestAnimationFrame(() => performance.mark('plot-frame'));
        }
      };
    },
    {
      path,
      stall: arm === 'render' ? delay : 0,
      replacement: arm === 'wrong' ? swapped.variables[0].values : null,
    }
  );
}

async function hoverCurve(page: Page) {
  const handle = await page.waitForFunction(
    () => {
      if (!performance.getEntriesByName('plot-frame', 'mark').length) return;
      const canvas = document.querySelector<HTMLCanvasElement>(
        '[data-testid="metric-panel"] canvas'
      );
      if (!canvas?.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.bottom > innerHeight || rect.top < 0 || !rect.width || !rect.height) return;
      window.addEventListener(
        'pointermove',
        (event) => {
          if (!event.isTrusted || event.target !== canvas) return;
          performance.mark('pointer');
          const observer = new MutationObserver(() => {
            const value = document.querySelector<HTMLElement>(
              '[data-testid="metric-hover-card"] [data-testid^="hover-row-value-"]'
            );
            if (!value?.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
              return;
            observer.disconnect();
            performance.mark('hover');
            requestAnimationFrame(() =>
              performance.mark('usable', { detail: value.innerText.replace(/\s+/g, ' ') })
            );
          });
          observer.observe(document.body, { childList: true, attributes: true, subtree: true });
        },
        { once: true, capture: true }
      );
      return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    },
    undefined,
    { timeout: 5000 }
  );
  const point = await handle.jsonValue();
  if (!point) throw new Error('Missing plot');
  await page.mouse.move(point.x, point.y);
  const readout = await page.waitForFunction(
    () => (performance.getEntriesByName('usable', 'mark')[0] as PerformanceMark)?.detail as string,
    undefined,
    { timeout: 3000 }
  );
  return readout.jsonValue();
}

function readProfile() {
  const canvas = document.querySelector<HTMLCanvasElement>('[data-testid="metric-panel"] canvas');
  const ctx = canvas?.getContext('2d');
  if (!canvas || !ctx) throw new Error('Missing canvas');
  const { width, height } = canvas;
  const color = getComputedStyle(document.documentElement).getPropertyValue('--chart-1').trim();
  const pixels = ctx.getImageData(0, 0, width, height).data;
  const rgb = Number.parseInt(color.slice(1), 16);
  const ys: number[] = [];
  for (let i = 0; i < pixels.length; i += 4) {
    // Antialiasing blends the line with grid pixels at a crossing.
    if (
      pixels[i + 3] >= 120 &&
      Math.abs(pixels[i] - (rgb >> 16)) < 30 &&
      Math.abs(pixels[i + 1] - ((rgb >> 8) & 255)) < 30 &&
      Math.abs(pixels[i + 2] - (rgb & 255)) < 30
    )
      ys[(i / 4) % width] = Math.floor(i / 4 / width);
  }
  const left = ys.findIndex(Number.isFinite);
  const right = ys.length - 1;
  if (
    left < 0 ||
    right - left < width * 0.65 ||
    ys.filter(Number.isFinite).length < (right - left) * 0.85
  )
    throw new Error('Missing curve');
  return [0, 1, 2, 3, 4].map((i) => {
    const column = Math.round(left + ((right - left) * i) / 4);
    return ys[column] ?? ys[column - 1] ?? ys[column + 1];
  });
}

function readTimings(runPath: string) {
  const mark = (name: string) => performance.getEntriesByName(name, 'mark')[0].startTime;
  const start = mark('row-click');
  if (document.hidden) throw new Error('Background browser tab');
  const requests = (performance.getEntriesByType('resource') as PerformanceResourceTiming[])
    .filter((r) => r.startTime >= start && r.startTime <= mark('usable'))
    .map((r) => {
      const url = new URL(r.name);
      const path = url.pathname;
      const app = r.serverTiming.find((t) => t.name === 'app');
      const route =
        path === runPath
          ? 'detail'
          : path === runPath + '/data'
            ? url.searchParams.has('metrics')
              ? 'filtered'
              : 'discovery'
            : path === runPath + '/ingestions'
              ? 'ingestions'
              : app?.description || r.initiatorType;
      return {
        route,
        start: r.startTime - start,
        headers: r.responseStart - start,
        end: r.responseEnd - start,
        bytes: r.transferSize,
        status: r.responseStatus,
        app: app?.duration,
      };
    });
  return {
    requests,
    total: mark('usable') - start,
    decoded: mark('data-decoded') - start,
    drawing: mark('drawing') - start,
    blocked: mark('resumed') - mark('drawing'),
    curve: mark('curve') - start,
    frame: mark('plot-frame') - start,
    pointer: mark('pointer') - start,
    hover: mark('hover') - start,
    frameToPointer: mark('pointer') - mark('plot-frame'),
    pointerToCard: mark('hover') - mark('pointer'),
  };
}

export async function observe(page: Page, arm: Arm, id: string, swapped: Data) {
  const path = '/api/runs/' + id;
  const dataPath = path + '/data';
  await page.goto('/runs/' + swapped.run_id);
  await page.getByTestId('metric-panel').locator('canvas').hover();
  await expect(page.getByTestId('metric-hover-card').getByText(/^3\s+g\/L$/)).toBeVisible();
  await page
    .locator('[data-sidebar="sidebar"]')
    .getByRole('link', { name: 'Runs', exact: true })
    .click();
  await expect(page.getByRole('img', { name: /trend over 5 readings/ })).toHaveCount(12);
  const row = page.getByRole('link', { name: 'pilot-01', exact: true });
  await row.waitFor();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  await expect(page.getByTestId('metric-panel')).toHaveCount(0);
  await page.setExtraHTTPHeaders({ 'x-open-run-control': arm });
  await instrument(page, arm, dataPath, swapped);
  const [detailResponse, response] = await Promise.all([
    page.waitForResponse((r) => new URL(r.url()).pathname === path),
    page.waitForResponse((r) => new URL(r.url()).pathname === dataPath),
    row.click(),
  ]);
  const readout = await hoverCurve(page);
  const profile = await page.evaluate(readProfile);
  const timing = await page.evaluate(readTimings, path);
  expect(timing.drawing).toBeGreaterThanOrEqual(timing.decoded);
  expect(response.headers()['x-open-run-delay-ms']).toBe(
    arm === 'server' ? String(delay) : undefined
  );
  if (arm === 'render') expect(timing.blocked).toBeGreaterThanOrEqual(delay - 1);
  const detail: components['schemas']['RunDetail'] = await detailResponse.json();
  expect(detail).toMatchObject({ id, name: 'pilot-01', data_revision: '1', status: 'completed' });
  const query = new URL(response.url()).searchParams;
  expect(query.get('rev')).toBe('1');
  expect(query.get('max_points')).toBe('1000');
  expect(query.get('catalog')).toBe(detail.catalog_fingerprint);
  const data: Data = await response.json();
  verifyData(data, id, [0.7, 1, 2, 4, 5]);
  expect(data.catalog_fingerprint).toBe(detail.catalog_fingerprint);
  expect(timing.requests.filter((r) => r.route === 'discovery')).toHaveLength(1);
  expect(timing.requests.filter((r) => r.route === 'filtered')).toHaveLength(0);
  expect(timing.requests.filter((r) => r.route === 'detail')).toHaveLength(1);
  await expect(page).toHaveURL((url) => url.pathname === '/runs/' + id);
  await expect(
    page.getByRole('heading', { level: 1, name: 'pilot-01', exact: true })
  ).toBeVisible();
  const panel = page.getByTestId('metric-panel');
  await expect(panel).toHaveCount(1);
  await expect(
    panel.getByRole('img', { name: /^Product concentration.*against elapsed hours$/ })
  ).toBeVisible();
  await expect(panel.getByText(/g\/L/).first()).toBeVisible();
  await expect(panel.getByText('showing 5 points', { exact: true })).toBeVisible();
  const card = page.getByTestId('metric-hover-card');
  await expect(card.getByText('2.0 h', { exact: true })).toBeVisible();
  await expect(card.getByText('Product concentration', { exact: true })).toBeVisible();
  const value = card.locator('[data-testid^="hover-row-value-"]');
  await expect(value).toBeVisible();
  await expect(value).toHaveText(readout);
  const rise = profile[0] - profile[4];
  // Normalize to the first and last points so axis ticks and margins can change.
  const correctLine =
    rise > 50 &&
    [0, 0.07, 0.302, 0.767, 1].every(
      (fraction, i) => Math.abs((profile[0] - profile[i]) / rise - fraction) < 0.04
    );
  const correctHover = readout === '2 g/L';
  const correct = correctLine && correctHover;
  if (arm === 'wrong') {
    expect({ correct, correctLine, correctHover, readout }).toEqual({
      correct: false,
      correctLine: false,
      correctHover: false,
      readout: '3 g/L',
    });
    expect(rise).toBeLessThan(-50);
    console.log('Wrong plot rejected by both the curve and the hover reading');
  } else {
    expect({ correctLine, correctHover }, JSON.stringify({ profile, readout })).toEqual({
      correctLine: true,
      correctHover: true,
    });
  }
  return { arm, correct, correctLine, correctHover, ...timing };
}
