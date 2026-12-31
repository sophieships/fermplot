import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { readFileSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';

const { test, expect } = createRequire(resolve('package.json'))('@playwright/test');
const tasks = JSON.parse(readFileSync(process.env.LAB_TASKS, 'utf8'));
const driver = process.env.LAB_DRIVER;
const password = process.env.BROWSER_JOURNEY_PASSWORD;

async function visibleReading(page, time) {
  const sheet = page.getByTestId('metric-table-sheet');
  if (!(await sheet.isVisible())) return null;
  const label = await sheet.getByRole('heading').innerText();
  const header = sheet.locator('th').filter({ hasText: label }).first();
  const unit = (await header.locator('span').allInnerTexts()).join('') || '—';
  const clipped = await sheet.getByText(/First .* of .* points/).count();
  const col = await header.evaluate((cell) => cell.cellIndex);
  const rows = sheet.locator('tbody tr');
  const times = await rows.locator('td:first-child').allInnerTexts();
  const candidates = times
    .map((t, i) => [Number(t), i])
    .filter(([t]) => Math.abs(t - time) <= 0.05);
  const index = time == null ? times.length - 1 : candidates.length === 1 ? candidates[0][1] : -1;
  const cell = rows.nth(index).locator('td').nth(col);
  const text =
    index >= 0 && !clipped && (await cell.count()) ? (await cell.innerText()).trim() : '';
  const value = text && Number.isFinite(Number(text)) ? text : null;
  return { label, unit, value, time: times[index] ?? null };
}

for (const { email, workspace, output, brief, checkpoint } of tasks) {
  test(
    output
      .split('/')
      .slice(checkpoint ? -2 : -1)
      .join('/'),
    async ({ page, baseURL }) => {
      const screens = [];
      async function capture(step, time) {
        const image = 'screen-' + (screens.length + 1) + '.png';
        await page.screenshot({ path: join(output, image), fullPage: true });
        const table = await visibleReading(page, time);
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
        if (checkpoint) {
          await promisify(execFile)(
            process.env.LAB_PYTHON,
            ['-m', 'tests.proving_ground.score', output, checkpoint],
            { cwd: resolve('../backend') }
          );
        }
      } catch (error) {
        if (!page.isClosed()) await capture('Browser error');
      await save({ error: error.message.split('\n')[0] });
        throw error;
      }
    }
  );
}
