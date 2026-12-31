import { expect, type Locator, type Page } from '@playwright/test';
import { test } from './workspace-fixtures';

async function checkResponsiveLayout(
  page: Page,
  path: string,
  ready: Locator,
  controls: Locator[]
) {
  for (const viewport of [
    { width: 1280, height: 800 },
    { width: 390, height: 844 },
  ]) {
    await test.step(`Keep controls in view at ${viewport.width}×${viewport.height}`, async () => {
      await page.setViewportSize(viewport);
      await page.goto(path);
      await expect(ready).toBeVisible({ timeout: 20_000 });
      await expect
        .poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), {
          message: 'Document width exceeds the viewport',
        })
        .toBeLessThanOrEqual(1);
      for (const control of [page.getByRole('button', { name: 'Toggle sidebar' }), ...controls]) {
        await expect(control).toBeVisible();
        await expect(control).toBeInViewport({ ratio: 0.99 });
        await expect
          .poll(
            () =>
              control.evaluate((element) => {
                const { left, right } = element.getBoundingClientRect();
                return Math.max(-left, right - window.innerWidth);
              }),
            { message: `${control} crosses the viewport edge` }
          )
          .toBeLessThanOrEqual(1);
      }
    });
  }
}

test('fits the Runs list toolbar on desktop and mobile', async ({ page, runs }) => {
  const run = page.getByRole('link', { name: runs.assay.name, exact: true });
  await checkResponsiveLayout(page, '/runs', run, [
    page.getByRole('textbox', { name: 'Search runs', exact: true }),
    page.getByRole('main').getByRole('link', { name: 'Upload', exact: true }),
  ]);
});

test('fits run navigation and actions on desktop and mobile', async ({ page, runs }) => {
  const run = page.getByRole('heading', { level: 1, name: runs.assay.name, exact: true });
  await checkResponsiveLayout(page, `/runs/${runs.assay.id}`, run, [
    page.getByRole('button', { name: 'Compare', exact: true }),
    page.getByRole('button', { name: 'More run actions' }),
    page.getByRole('tab', { name: 'Overview', exact: true }),
    page.getByRole('tab', { name: 'Data', exact: true }),
  ]);
});

test('fits the populated Compare toolbar on desktop and mobile', async ({ page, runs }) => {
  const selection = new URLSearchParams({ runs: runs.comparison.map((run) => run.id).join(',') });
  const plot = page.getByRole('img', { name: /^Temperature: 2 independent series in 2 runs/ });
  await checkResponsiveLayout(page, `/analytics/compare?${selection}`, plot, [
    page.getByRole('button', { name: 'Copy link', exact: true }),
    page.getByRole('button', { name: 'Export', exact: true }),
  ]);
});

test('fits the Experiments search and create controls on desktop and mobile', async ({
  page,
  study,
}) => {
  const experiment = page.getByRole('link', { name: study.name, exact: true });
  await checkResponsiveLayout(page, '/experiments', experiment, [
    page.getByRole('searchbox', { name: 'Search experiments and notes', exact: true }),
    page.getByRole('button', { name: 'New experiment', exact: true }),
  ]);
});
