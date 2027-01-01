import { resolve } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, type Page, type Response } from '@playwright/test';
import { test } from './browser-errors';
import { deniesFraming } from './frame-ancestors';
import { csvFixtures, uploadRuns } from './workspace-fixtures';

async function signIn(page: Page) {
  const password = process.env.BROWSER_JOURNEY_PASSWORD;
  if (!password) throw new Error('Run the browser journey with make ci-browser-journey');
  await page.getByLabel('Email', { exact: true }).fill('browser-journey@example.test');
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page).toHaveURL(/\/runs$/);
}

async function openSignIn(page: Page) {
  const response = await page.goto('/login');
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
  return response;
}

function expectSecurityHeaders(response: Response | null) {
  expect(response?.status()).toBe(200);
  const headers = response?.headers();
  expect.soft(headers, `F4 headers on ${response?.url()}`).toMatchObject({
    'strict-transport-security': 'max-age=31536000',
    'x-content-type-options': 'nosniff',
    'referrer-policy': 'strict-origin-when-cross-origin',
    'x-frame-options': 'DENY',
    'permissions-policy': 'camera=(), microphone=(), geolocation=()',
  });
  const policy = headers?.['content-security-policy'];
  expect
    .soft(deniesFraming(policy), `Effective frame-ancestors on ${response?.url()} in ${policy}`)
    .toBe(true);
}

async function scan(page: Page, screen: string, scope?: string) {
  await test.step(`Scan ${screen} with axe`, async () => {
    const axe = new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']);
    if (scope) axe.include(scope);
    const { violations } = await axe.analyze();
    const findings = violations.map(({ id, nodes }) => ({
      id,
      targets: nodes.map((node) => node.target),
    }));
    expect.soft(findings, `${screen} accessibility violations`).toEqual([]);
  });
}

test('signs in, opens a run, and keeps the new name after reload', async ({
  page,
  expectResponseDuring,
}) => {
  const [run] = await uploadRuns('browser-journey');
  expectSecurityHeaders(
    await expectResponseDuring('Open sign-in while signed out', '/api/auth/me', 401, () =>
      openSignIn(page)
    )
  );
  await signIn(page);
  expectSecurityHeaders(await page.reload());
  await expect(page.getByRole('heading', { name: 'Runs', exact: true })).toBeVisible();
  const runLink = page.getByRole('link', { name: run.name, exact: true });
  await runLink.waitFor();
  await scan(page, 'runs list');
  await runLink.click();

  await expect(page).toHaveURL((url) => url.pathname === `/runs/${run.id}`);
  const actions = page.getByRole('button', { name: 'More run actions', exact: true });
  await expect(actions).toBeVisible();
  await scan(page, 'run detail');
  await actions.click();
  await page.getByRole('menuitem', { name: 'Rename run' }).click();
  const dialog = page.getByRole('dialog', { name: 'Rename run' });
  await expect(dialog).toBeVisible();
  const name = dialog.getByRole('textbox', { name: 'Name', exact: true });
  // Axe must measure the fully opened dialog, because the fade changes contrast.
  await name.click({ trial: true });
  await scan(page, 'rename dialog', '[role="dialog"]');

  await name.fill('Renamed by the browser journey');
  await dialog.getByRole('radio', { name: 'Correction', exact: true }).click();
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog).toBeHidden();
  await page.reload();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Renamed by the browser journey', exact: true })
  ).toBeVisible();

  await test.step('Keep only the session cookies after toggling the sidebar', async () => {
    await page.getByRole('button', { name: 'Toggle sidebar', exact: true }).click();
    const cookies = await page.context().cookies();
    expect(cookies.map(({ name }) => name).sort()).toEqual(['fermplot_access', 'fermplot_refresh']);
  });
});

test('redirects a signed-out run visit to sign-in', async ({ page, expectResponseDuring }) => {
  const [run] = await uploadRuns('browser-journey');
  await expectResponseDuring(
    'Follow the signed-out run redirect',
    '/api/auth/me',
    401,
    async () => {
      await page.goto(`/runs/${run.id}`);
      await expect(page).toHaveURL(
        (url) => url.pathname === '/login' && url.searchParams.get('next') === `/runs/${run.id}`
      );
      await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
    },
    2
  );
});

test('shows not-found for a run in another workspace', async ({ page, expectResponseDuring }) => {
  const [run] = await uploadRuns('browser-journey-other');
  await expectResponseDuring('Open sign-in while signed out', '/api/auth/me', 401, () =>
    openSignIn(page)
  );
  await signIn(page);
  await expectResponseDuring(
    'Open the other workspace run',
    `/api/runs/${run.id}`,
    404,
    async () => {
      await page.goto(`/runs/${run.id}`);
      await expect(page.getByRole('heading', { name: 'Run not found', exact: true })).toBeVisible();
      await expect(page.getByRole('link', { name: 'Back to runs' })).toHaveAttribute(
        'href',
        '/runs'
      );
    }
  );
});

test('uploads a CSV and plots the ingested run', async ({ page, expectResponseDuring }) => {
  await expectResponseDuring('Open sign-in while signed out', '/api/auth/me', 401, () =>
    openSignIn(page)
  );
  await signIn(page);
  await page.setViewportSize({ width: 720, height: 450 });
  await page.getByRole('button', { name: 'Toggle sidebar' }).click();
  await page
    .getByRole('dialog', { name: 'Sidebar' })
    .getByRole('link', { name: 'Upload', exact: true })
    .click();
  await expect(page.getByRole('dialog', { name: 'Sidebar' })).toBeHidden();
  await expect(page.getByRole('heading', { name: 'Upload', exact: true })).toBeVisible();
  await page.setViewportSize({ width: 1024, height: 768 });
  await expect(page.getByRole('link', { name: 'See all data sources' })).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
    .toBeLessThanOrEqual(1);
  await page.getByLabel(/Browse for files/).setInputFiles(resolve(csvFixtures, 'aligned.csv'));
  await page.getByLabel('Read file as').selectOption({ label: 'Time-series measurements' });
  await page.getByRole('button', { name: 'Upload', exact: true }).click();

  const complete = page.getByRole('status').filter({ hasText: 'Ingestion complete' });
  await expect(complete).toBeVisible({ timeout: 20_000 });
  await complete.getByRole('link', { name: 'View run', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'aligned', exact: true })).toBeVisible();
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  const plot = page.getByRole('img', { name: /^Product concentration.*against elapsed hours$/ });
  const canvas = plot.locator('canvas');
  await expect(canvas).toBeVisible();
  await canvas.hover();
  await expect(page.getByRole('tooltip').getByText(/^2\s+g\/L$/)).toBeVisible();
});

test('compares two runs on the same chart', async ({ page, expectResponseDuring }) => {
  const runs = await uploadRuns(
    'browser-journey',
    resolve(csvFixtures, 'aligned-clock.csv'),
    resolve(csvFixtures, 'edge.csv')
  );
  await expectResponseDuring('Open sign-in while signed out', '/api/auth/me', 401, () =>
    openSignIn(page)
  );
  await signIn(page);
  const sidebar = page.locator('[data-sidebar="sidebar"]');
  await sidebar.getByRole('link', { name: 'Upload', exact: true }).click();
  const recent = page.locator('#recent-uploads');
  for (const run of runs) {
    const upload = recent.getByRole('listitem').filter({ hasText: `${run.name}.csv` });
    await expect(upload.getByText('Completed', { exact: true })).toBeVisible({ timeout: 20_000 });
  }
  await sidebar.getByRole('link', { name: 'Runs', exact: true }).click();
  await page.setViewportSize({ width: 720, height: 450 });
  for (const run of runs) {
    await page.getByRole('checkbox', { name: `Select ${run.name}`, exact: true }).check();
  }
  await page.getByRole('button', { name: 'Compare 2 runs', exact: true }).click();

  await expect(page).toHaveURL((url) => url.pathname === '/analytics/compare');
  await page.setViewportSize({ width: 1280, height: 720 });
  const plot = page.getByRole('img', {
    name: /^Temperature: 2 independent series in 2 runs/,
  });
  const canvas = plot.locator('canvas');
  await expect(canvas).toBeVisible();
  await canvas.hover();
  const tooltip = page.getByRole('tooltip');
  for (const run of runs) {
    await expect(tooltip.getByText(run.name, { exact: true })).toBeVisible();
  }
});

test('plots known and unreviewed readings on first upload', async ({
  page,
  expectResponseDuring,
}) => {
  await expectResponseDuring('Open sign-in while signed out', '/api/auth/me', 401, () =>
    openSignIn(page)
  );
  await signIn(page);
  await page.goto('/upload');
  await page.getByLabel(/Browse for files/).setInputFiles({
    name: 'first-culture.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'Time (h),Temperature (°C),pH (pH),DO (%),OD600 (AU),Glucose (g/L),Agitation\n0,25,7,50,0.1,10,300\n1,26,7.1,51,0.2,9,310\n'
    ),
  });
  await page.getByLabel('Read file as').selectOption({ label: 'Time-series measurements' });
  await page.getByRole('button', { name: 'Upload', exact: true }).click();
  const complete = page.getByRole('status').filter({ hasText: 'Ingestion complete' });
  await complete.getByRole('link', { name: 'View run', exact: true }).click({ timeout: 20000 });
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  await expect(page.getByRole('img', { name: /against elapsed hours$/ })).toHaveCount(6);
  await expect(page.getByText(/Agitation · As reported · No unit in file/)).toBeVisible();
  await page.getByRole('link', { name: 'Review mapping', exact: true }).click();
  await expect(page.getByRole('row').filter({ hasText: 'Agitation' })).toBeVisible();
});
