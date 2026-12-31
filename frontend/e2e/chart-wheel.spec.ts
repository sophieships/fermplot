import { expect, type Locator, type Page } from '@playwright/test';
import { test } from './workspace-fixtures';

async function scrollThenZoom(page: Page, canvas: Locator) {
  await canvas.evaluate((element) => element.scrollIntoView({ block: 'center' }));
  await canvas.hover();
  await expect(page.getByRole('tooltip').getByText('1.0 h', { exact: true })).toBeVisible();
  const top = () => canvas.evaluate((element) => element.getBoundingClientRect().top);
  const before = await top();
  await page.mouse.wheel(0, -64);
  await expect.poll(top).toBeGreaterThan(before);
  await canvas.hover();
  await expect(page.getByRole('tooltip').getByText('1.0 h', { exact: true })).toBeVisible();
  await page.keyboard.down('Shift');
  await page.mouse.wheel(0, -120);
  await page.keyboard.up('Shift');
}

async function nextWindow(page: Page) {
  const response = await page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname.endsWith('/data') && url.searchParams.has('start_hours') && response.ok();
  });
  await response.finished();
  const params = new URL(response.url()).searchParams;
  const start = Number(params.get('start_hours'));
  return { start, width: Number(params.get('end_hours')) - start };
}

test('scrolls the page over Run Data and Compare charts and zooms with Shift+wheel', async ({
  page,
  runs,
}) => {
  await page.setViewportSize({ width: 1280, height: 440 });
  const [first, second] = runs.comparison;
  await page.goto(`/runs/${first.id}`);
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  const run = page.getByRole('img', { name: /^Temperature.*against elapsed hours/ });
  await run.locator('canvas').waitFor();
  await run.focus();
  await page.keyboard.press('Home');
  const reading = page.getByRole('tooltip');
  await expect(reading.getByText('0.0 h', { exact: true })).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await expect(reading.getByText('1.0 h', { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(reading).toBeHidden();
  const zoomed = nextWindow(page);
  await scrollThenZoom(page, run.locator('canvas'));
  await expect(page.getByRole('button', { name: 'Reset zoom' })).toBeVisible();

  const zoom = await zoomed;
  await expect(page.getByText('Updating the visible window…')).toBeHidden();
  const bounds = await run.locator('canvas').boundingBox();
  if (!bounds) throw new Error('Missing zoomed chart');
  const dragged = nextWindow(page);
  const y = bounds.y + bounds.height / 2;
  await page.mouse.move(bounds.x + bounds.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(bounds.x + bounds.width / 3, y, { steps: 3 });
  await page.mouse.up();
  const drag = await dragged;
  expect(drag.start).toBeGreaterThan(zoom.start);
  expect(drag.width).toBeCloseTo(zoom.width);
  await expect(page.getByText('Updating the visible window…')).toBeHidden();
  const shifted = nextWindow(page);
  await run.press('Shift+ArrowLeft');
  const back = await shifted;
  expect(back.start).toBeLessThan(drag.start);
  expect(back.width).toBeCloseTo(zoom.width);

  await page.goto(
    `/analytics/compare?runs=${first.id},${second.id}&metrics=temperature&align=elapsed`
  );
  const compare = page.getByRole('img', { name: /^Temperature: 2 independent series in 2 runs/ });
  const canvas = compare.locator('canvas');
  await canvas.waitFor();
  await compare.focus();
  await page.keyboard.press('ArrowRight');
  await expect(reading.getByText('0.0 h', { exact: true })).toBeVisible();
  await page.keyboard.press('=');
  await expect(reading).toBeHidden();
  await page.keyboard.press('-');
  const nearStart = { position: { x: 100, y: 90 } };
  await canvas.hover(nearStart);
  const card = page.getByRole('tooltip');
  await expect(card.getByText('0.0 h', { exact: true })).toBeVisible();
  await scrollThenZoom(page, canvas);
  await expect(card).toBeHidden();
  // Only the middle of the three hourly readings remains inside the zoomed window.
  await canvas.hover(nearStart);
  await expect(card.getByText('1.0 h', { exact: true })).toBeVisible();
});

test('Overlay keeps the full axis through a drag and a quick reset and zoom', async ({
  page,
  runs,
}) => {
  await page.goto(`/runs/${runs.comparison[0].id}`);
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  await page.getByText('Overlay', { exact: true }).click();
  const chart = page.getByRole('img', { name: 'Run overlay against elapsed hours' });
  const canvas = chart.locator('canvas');
  await canvas.waitFor();
  await canvas.scrollIntoViewIfNeeded();
  const zoomed = nextWindow(page);
  await chart.press('=');
  expect(await zoomed).toEqual({ start: 0.5, width: 1 });
  await expect(page.getByText('Updating the visible window…')).toBeHidden();

  const bounds = await canvas.boundingBox();
  if (!bounds) throw new Error('Missing overlay chart');
  const dragged = nextWindow(page);
  const y = bounds.y + bounds.height / 2;
  await page.mouse.move(bounds.x + bounds.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(bounds.x + bounds.width * 0.3, y, { steps: 12 });
  await page.mouse.up();
  const drag = await dragged;
  expect(drag.start).toBeGreaterThan(0.65);
  expect(drag.width).toBeCloseTo(1);
  await expect(page.getByText('Updating the visible window…')).toBeHidden();

  const shifted = nextWindow(page);
  await chart.press('-');
  await chart.press('=');
  await chart.press('Shift+ArrowRight');
  expect(await shifted).toEqual({ start: 0.75, width: 1 });
});
