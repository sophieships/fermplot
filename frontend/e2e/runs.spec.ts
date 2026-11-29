import { execFile } from 'node:child_process';
import { resolve } from 'node:path';
import { promisify } from 'node:util';
import AxeBuilder from '@axe-core/playwright';
import { expect, type Page, type Response, test } from '@playwright/test';

const runFixture = promisify(execFile);

async function uploadRun(workspace = 'browser-journey'): Promise<{ id: string; name: string }> {
  if (!process.env.BACKEND_URL) {
    throw new Error('Run the browser journey with make ci-browser-journey');
  }
  const { stdout } = await runFixture(
    'uv',
    ['run', 'python', '-m', 'tests.browser_journey', 'upload', workspace],
    { cwd: resolve('../backend'), timeout: 30_000 }
  );
  return JSON.parse(stdout);
}

async function signIn(page: Page) {
  const password = process.env.BROWSER_JOURNEY_PASSWORD;
  if (!password) throw new Error('Run the browser journey with make ci-browser-journey');
  await page.getByLabel('Email', { exact: true }).fill('browser-journey@example.test');
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page).toHaveURL(/\/runs$/);
}

function expectSecurityHeaders(response: Response | null) {
  expect(response?.status()).toBe(200);
  expect.soft(response?.headers(), `F4 headers on ${response?.url()}`).toMatchObject({
    'strict-transport-security': 'max-age=31536000',
    'x-content-type-options': 'nosniff',
    'referrer-policy': 'strict-origin-when-cross-origin',
    'content-security-policy': expect.stringMatching(/(?:^|;\s*)frame-ancestors 'none'\s*(?:;|$)/),
    'x-frame-options': 'DENY',
    'permissions-policy': 'camera=(), microphone=(), geolocation=()',
  });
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

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors({ filter: 'all' }), 'uncaught browser errors').toEqual([]);
});

test('signs in, opens a run, and keeps the new name after reload', async ({ page }) => {
  const run = await uploadRun();
  expectSecurityHeaders(await page.goto('/login'));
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
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog).toBeHidden();
  await page.reload();
  await expect
    .soft(
      page.getByRole('heading', { level: 1, name: 'Renamed by the browser journey', exact: true })
    )
    .toBeVisible();

  // The initial session probe answers 401 before the signed-out user submits the form.
  const sessionProbe = new URL('/api/auth/me', page.url()).href;
  const errors = (await page.consoleMessages({ filter: 'all' }))
    .filter((message) => message.type() === 'error')
    .map((message) => `${message.location().url} ${message.text()}`)
    .filter(
      (message) =>
        message !==
        `${sessionProbe} Failed to load resource: the server responded with a status of 401 (Unauthorized)`
    );
  expect(errors, 'browser console errors').toEqual([]);
});

test('redirects a signed-out run visit to sign-in', async ({ page }) => {
  const run = await uploadRun();
  await page.goto(`/runs/${run.id}`);
  await expect(page).toHaveURL(
    (url) => url.pathname === '/login' && url.searchParams.get('next') === `/runs/${run.id}`
  );
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
});

test('shows not-found for a run in another workspace', async ({ page }) => {
  const run = await uploadRun('browser-journey-other');
  await page.goto('/login');
  await signIn(page);
  await page.goto(`/runs/${run.id}`);
  await expect(page.getByRole('heading', { name: 'Run not found', exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Back to runs' })).toHaveAttribute('href', '/runs');
});
