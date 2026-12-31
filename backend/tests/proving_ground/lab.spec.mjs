import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';

const { test, expect } = createRequire(resolve('package.json'))('@playwright/test');
const tasks = JSON.parse(process.env.LAB_TASKS);
const driver = process.env.LAB_DRIVER;
const password = process.env.BROWSER_JOURNEY_PASSWORD;

for (const { email, output, brief } of tasks) {
  test(email, async ({ page, baseURL }) => {
    await page.goto('/login');
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Password', { exact: true }).fill(password);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page).toHaveURL(/\/runs$/, { timeout: 30_000 });
    await expect(page.getByRole('heading', { name: 'Runs', exact: true })).toBeVisible();
    const screens = [];
    async function capture(step) {
      const image = 'screen-' + (screens.length + 1) + '.png';
      await page.screenshot({ path: join(output, image), fullPage: true });
      screens.push({
        step,
        image,
        url: new URL(page.url()).pathname,
        text: await page.locator('body').innerText(),
      });
    }
    delete process.env.LAB_TASKS;
    delete process.env.BROWSER_JOURNEY_PASSWORD;
    const { default: drive } = await import(driver);
    const attempt = await drive({ ...brief, address: baseURL }, page, capture);
    await capture('Final screen');
    await writeFile(join(output, 'attempt.json'), JSON.stringify({ ...attempt, screens }, null, 2));
  });
}
