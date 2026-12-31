import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { expect } from '@playwright/test';
import { csvFixtures, test, uploadRuns } from './workspace-fixtures';

test('uploads readings to a template draft and keeps its setup', async ({
  page,
  workspaceSlug,
}) => {
  const [source] = await uploadRuns(workspaceSlug);
  const template = `Bench ${randomUUID().slice(0, 8)}`;
  await page.goto(`/runs/${source.id}`);
  await page.getByRole('button', { name: 'New run like this one' }).click();
  await page.getByText('Save as template').click();
  await page.getByLabel('Template name').fill(template);
  await page.getByLabel('Medium', { exact: true }).fill('LB');
  await page.getByRole('button', { name: 'Save template' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.goto('/runs');
  const name = `${template} 01`;
  async function openTemplate(version: number) {
    await page.getByRole('button', { name: 'Run templates' }).click();
    await page.getByLabel('Run template', { exact: true }).click();
    await page.getByRole('option', { name: `${template} · v${version}` }).click();
    await expect(page.getByLabel('Run name', { exact: true })).toHaveValue(name);
  }
  await openTemplate(1);
  await page.getByText('Edit template').click();
  await page.getByLabel('Medium', { exact: true }).fill('M9');
  await page.getByRole('button', { name: 'Save template' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await openTemplate(2);
  await expect(page.getByLabel('Medium', { exact: true })).toHaveValue('M9');
  await page.getByRole('button', { name: 'Create run', exact: true }).click();
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  const draft = new URL(page.url()).pathname;
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  await expect(page.getByText('Upload a file to add measurements to this draft.')).toBeVisible();
  await page.getByRole('link', { name: 'Upload run data' }).click();
  await expect(page.getByRole('heading', { name: `Upload to ${name}` })).toBeVisible();
  await page.getByLabel(/Browse for files/).setInputFiles(resolve(csvFixtures, 'aligned.csv'));
  await page.getByLabel('Read file as').selectOption({ label: 'Time-series measurements' });
  await page.getByRole('button', { name: 'Upload', exact: true }).click();
  const complete = page.getByRole('status').filter({ hasText: 'Ingestion complete' });
  await expect(complete).toBeVisible({ timeout: 20000 });
  await complete.getByRole('link', { name: 'View run', exact: true }).click();
  await expect(page).toHaveURL((url) => url.pathname === draft);
  await page.getByRole('tab', { name: 'Data', exact: true }).click();
  const plot = page.getByRole('img', { name: /^Product concentration.*against elapsed hours$/ });
  await expect(plot.locator('canvas')).toBeVisible();
  await page.getByRole('tab', { name: 'Overview', exact: true }).click();
  await expect(page.getByText('M9', { exact: true })).toBeVisible();
});
