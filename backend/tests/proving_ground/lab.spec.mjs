import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';

const { test, expect } = createRequire(resolve('package.json'))('@playwright/test');
const tasks = JSON.parse(process.env.LAB_TASKS);
const driver = process.env.LAB_DRIVER;
const password = process.env.BROWSER_JOURNEY_PASSWORD;

async function visibleReading(page) {
  const sheet = page.getByTestId('metric-table-sheet');
  if (!(await sheet.isVisible())) return null;
  const label = await sheet.getByRole('heading').innerText();
  const header = sheet.locator('th').filter({ hasText: label }).first();
  const unit = (await header.locator('span').allInnerTexts()).join('') || '—';
  const clipped = await sheet.getByText(/First .* of .* points/).count();
  const col = await header.evaluate((cell) => cell.cellIndex);
  const cell = sheet.locator('tbody tr').last().locator('td').nth(col);
  const text = !clipped && (await cell.count()) ? (await cell.innerText()).trim() : '';
  const value = text && Number.isFinite(Number(text)) ? text : null;
  return { label, unit, value };
}

for (const { email, workspace, output, brief } of tasks) {
  test(output.split('/').pop(), async ({ page, baseURL }) => {
    const screens = [];
    async function capture(step) {
      const image = 'screen-' + (screens.length + 1) + '.png';
      await page.screenshot({ path: join(output, image), fullPage: true });
      const table = await visibleReading(page);
      screens.push({
        step,
        image,
        url: new URL(page.url()).pathname,
        text: await page.locator('body').innerText(),
        table,
      });
      return table;
    }
    const save = (attempt) =>
      writeFile(join(output, 'attempt.json'), JSON.stringify({ ...attempt, screens }, null, 2));
    try {
      await page.goto('/login');
      await page.getByLabel('Email', { exact: true }).fill(email);
      await page.getByLabel('Password', { exact: true }).fill(password);
      const [login] = await Promise.all([
        page.waitForResponse((r) => r.url().endsWith('/api/auth/login')),
        page.getByRole('button', { name: 'Sign in', exact: true }).click(),
      ]);
      if (workspace) {
        const user = await login.json();
        if (user.workspaces.length !== 1 || user.workspaces[0].id !== workspace)
          throw new Error('Use an account belonging only to the selected workspace.');
      }
      await expect(page).toHaveURL(/\/runs$/, { timeout: 30_000 });
      await expect(page.getByRole('heading', { name: 'Runs', exact: true })).toBeVisible();
      delete process.env.LAB_TASKS;
      delete process.env.BROWSER_JOURNEY_PASSWORD;
      const { default: drive } = await import(driver);
      const attempt = await drive({ ...brief, address: baseURL }, page, capture);
      await capture('Final screen');
      await save(attempt);
    } catch (error) {
      await save({ error: error.message.split('\n')[0] });
      throw error;
    }
  });
}
