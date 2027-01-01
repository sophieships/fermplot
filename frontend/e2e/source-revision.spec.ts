import { readFile } from 'node:fs/promises';
import { expect } from '@playwright/test';
import { unzipSync } from 'fflate';
import { allowRetainedStorage } from './scientific-fixtures';
import { test } from './workspace-fixtures';

function exportFile(reading: number) {
  return {
    name: 'culture.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(`Time (h),Product Concentration (g/L)\n0,1\n1,${reading}\n2,2\n`),
  };
}

test('marks the saved maximum stale when a revised export changes the peak', async ({
  page,
  workspace,
}, testInfo) => {
  await allowRetainedStorage(workspace.headers['X-Workspace-ID'], testInfo.outputPath());
  await page.goto('/runs');
  await page
    .locator('[data-sidebar="sidebar"]')
    .getByRole('link', { name: 'Upload', exact: true })
    .click();
  await page.getByLabel(/Browse for files/).setInputFiles(exportFile(3.5));
  await page.getByLabel('Read file as').selectOption({ label: 'Time-series measurements' });
  await page.getByRole('button', { name: 'Upload', exact: true }).click();
  const complete = page.getByRole('status').filter({ hasText: 'Ingestion complete' });
  await complete.getByRole('link', { name: 'View run', exact: true }).click({ timeout: 20_000 });

  async function previewMaximum() {
    await page.getByRole('tab', { name: 'Analysis' }).click();
    await page.getByRole('button', { name: 'Add calculation' }).click();
    await page.getByRole('combobox', { name: 'Quantity', exact: true }).selectOption({
      label: 'Maximum',
    });
    await page.getByRole('button', { name: 'Preview', exact: true }).click();
  }

  await previewMaximum();
  await expect(page.getByText('3.5 g/L', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Save quantity' }).click();
  const saved = page.getByRole('listitem').filter({
    has: page.getByRole('heading', { name: 'Maximum', exact: true }),
  });
  await expect(saved.getByText('3.5 g/L', { exact: true })).toBeVisible({ timeout: 20_000 });

  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download Excel' }).click();
  const workbook = unzipSync(await readFile(await (await download).path()));
  expect(workbook['xl/workbook.xml'].length).toBeGreaterThan(0);

  await page.getByRole('tab', { name: /^Mappings/ }).click();
  const picker = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Check newer file' }).click();
  await (await picker).setFiles(exportFile(4.5));
  const review = page.getByRole('dialog', { name: 'Replace the earlier version' });
  await expect(review.getByText('2 unchanged · 0 new · 1 changed · 0 missing')).toBeVisible();
  await review.getByText('Changed readings').click();
  await expect(review.getByText(/3\.5 → 4\.5/)).toBeVisible();
  await review.getByRole('radio', { name: 'Correction' }).click();
  await review.getByRole('button', { name: 'Replace the earlier version' }).click();
  await expect(review).toBeHidden();

  await previewMaximum();
  await expect(saved.getByText(/Previous result · Stale · the run data changed/)).toBeVisible();
  await expect(page.getByText('4.5 g/L', { exact: true })).toBeVisible();
});
