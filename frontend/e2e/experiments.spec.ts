import { expect, type Page } from '@playwright/test';
import { test } from './workspace-fixtures';

async function openStudy(page: Page, study: { id: string; name: string }) {
  await page.goto('/runs');
  await page
    .locator('[data-sidebar="sidebar"]')
    .getByRole('link', { name: 'Experiments', exact: true })
    .click();
  await expect(page.getByRole('heading', { level: 1, name: 'Experiments' })).toBeVisible();
  await page.getByRole('link', { name: study.name, exact: true }).click();
  await expect(page).toHaveURL((url) => url.pathname === `/experiments/${study.id}`);
  await expect(
    page.getByRole('heading', { level: 1, name: study.name, exact: true })
  ).toBeVisible();
}

test('shows the designed runs and response in the Results matrix', async ({
  page,
  runs,
  study,
}) => {
  await openStudy(page, study);
  await page.getByRole('tab', { name: 'Results', exact: true }).click();

  const matrix = page.getByRole('table', { name: /^Runs by response/ });
  await expect(matrix.getByRole('columnheader', { name: /Peak temperature/ })).toBeVisible();
  await expect(matrix.getByRole('columnheader', { name: /Feed setting/ })).toBeVisible();
  const [first, second] = runs.comparison;
  for (const [run, feedSetting] of [
    [first, '2'],
    [second, '4'],
  ] as const) {
    const row = matrix.getByRole('row').filter({ hasText: run.name });
    await expect(row.getByRole('cell', { name: feedSetting, exact: true })).toBeVisible();
  }
});

test('navigates between study design, run bindings, and Effects', async ({ page, runs, study }) => {
  await openStudy(page, study);
  await expect(page.getByRole('region', { name: 'Experiment overview' })).toBeVisible();

  const tabs = page.getByRole('tablist', { name: 'Experiment sections' });
  await tabs.getByRole('tab', { name: 'Design', exact: true }).click();
  const factors = page.getByRole('region', { name: 'Factor definitions' });
  await expect(factors.getByText('Feed setting', { exact: true })).toBeVisible();

  await tabs.getByRole('tab', { name: 'Runs', exact: true }).click();
  const boundRun = page.getByRole('link', { name: runs.comparison[0].name, exact: true });
  await expect(boundRun).toBeVisible();
  await expect(boundRun).toHaveAttribute('href', `/runs/${runs.comparison[0].id}`);

  await tabs.getByRole('tab', { name: 'Results', exact: true }).click();
  await page.getByRole('tab', { name: 'Effects', exact: true }).click();
  const effects = page.getByRole('region', { name: 'Effects of Peak temperature' });
  await expect(effects.getByRole('heading', { name: 'Fit withheld' })).toBeVisible();
  for (const run of runs.comparison) {
    const link = page.getByRole('link', { name: run.name, exact: true });
    const entry = effects.getByRole('listitem').filter({ has: link });
    await expect(entry.getByText('Not computed', { exact: true })).toBeVisible();
  }
  await expect(page.getByRole('table', { name: /^Runs by response/ })).toBeHidden();
});
