import { randomUUID } from 'node:crypto';
import { expect } from '@playwright/test';
import { test } from './workspace-fixtures';

test('opens a run from the keyboard command palette', async ({ page, runs }) => {
  const [run] = runs.comparison;
  await page.goto('/runs');
  await expect(page.getByRole('heading', { level: 1, name: 'Runs' })).toBeVisible();
  await page.keyboard.press('ControlOrMeta+k');

  const palette = page.getByRole('dialog', { name: 'Command palette' });
  const search = palette.getByRole('combobox', { name: 'Search records and pages' });
  await search.fill(run.name);
  const option = palette
    .getByRole('group', { name: 'Runs', exact: true })
    .getByRole('option', { name: new RegExp(run.name) });
  await expect(option).toHaveAttribute('aria-selected', 'true');
  await search.press('Enter');

  await expect(palette).toBeHidden();
  await expect(page).toHaveURL((url) => url.pathname === `/runs/${run.id}`);
  await expect(page.getByRole('heading', { level: 1, name: run.name, exact: true })).toBeVisible();
});

test('records a sample and its glucose assay from the run', async ({ page, runs }) => {
  await page.goto(`/runs/${runs.assay.id}`);
  await page.getByRole('tab', { name: /^Assays\b/ }).click();
  await expect(page.getByText('No assay results recorded for this run.')).toBeVisible();

  await page.getByLabel('Sample code', { exact: true }).fill('Browser sample');
  await page.getByLabel('Sample time (h)', { exact: true }).fill('1');
  await page.getByLabel('Analyte', { exact: true }).click();
  await page.getByLabel('Search metrics', { exact: true }).fill('Glucose concentration');
  await page.getByRole('option', { name: /Glucose concentration/ }).click();
  await page.getByRole('combobox', { name: 'Unit', exact: true }).click();
  await page.getByRole('option', { name: 'g/L', exact: true }).click();
  await page.getByLabel('Value', { exact: true }).fill('4.5');
  await page.getByRole('button', { name: 'Save assay result' }).click();

  const sample = page.getByRole('table', { name: 'Samples', exact: true });
  await expect(sample.getByRole('cell', { name: 'Browser sample', exact: true })).toBeVisible();
  const reading = page
    .getByRole('table', { name: 'Assay results' })
    .getByRole('row')
    .filter({ hasText: 'Browser sample' });
  await expect(reading.getByRole('cell', { name: 'Glucose concentration' })).toBeVisible();
  await expect(reading.getByRole('cell', { name: '4.5', exact: true })).toBeVisible();
  await expect(reading.getByRole('cell', { name: 'g/L', exact: true })).toBeVisible();
});

test('creates a board and reopens it from the Boards list', async ({ page }) => {
  await page.goto('/runs');
  const boards = page.locator('[data-sidebar="sidebar"]').getByRole('link', { name: 'Boards' });
  await boards.click();
  await expect(page.getByRole('heading', { level: 1, name: 'Boards' })).toBeVisible();
  await page.getByRole('button', { name: 'New board' }).click();

  const title = `Browser board ${randomUUID().slice(0, 8)}`;
  const dialog = page.getByRole('dialog', { name: 'New board' });
  await dialog.getByRole('textbox', { name: 'Title' }).fill(title);
  await dialog.getByRole('button', { name: 'Create board' }).click();
  const heading = page.getByRole('heading', { level: 1, name: title, exact: true });
  await expect(heading).toBeVisible();
  const boardUrl = page.url();

  await boards.click();
  await page.getByRole('link', { name: title, exact: true }).click();
  await expect(page).toHaveURL(boardUrl);
  await expect(heading).toBeVisible();
});

test('opens Artifacts and Reports from workspace navigation', async ({ page }) => {
  await page.goto('/runs');
  const sidebar = page.locator('[data-sidebar="sidebar"]');
  await sidebar.getByRole('link', { name: 'Artifacts', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Artifacts' })).toBeVisible();
  await expect(page.getByText('No artifact has been saved in this workspace yet.')).toBeVisible();

  await sidebar.getByRole('link', { name: 'Reports', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Reports' })).toBeVisible();
  await expect(page.getByText('No report has been published in this workspace yet.')).toBeVisible();
  await page.getByRole('link', { name: 'Open boards', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Boards' })).toBeVisible();
});
