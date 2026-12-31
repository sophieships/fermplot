import { randomUUID } from 'node:crypto';
import { expect, type Locator, type Page } from '@playwright/test';
import { expectIngested, test } from './scientific-fixtures';
import { uploadRuns } from './workspace-fixtures';

async function expectFit(scope: Page | Locator) {
  const effects = scope.getByRole('region', { name: 'Effects of Peak product' });
  const terms = effects.getByRole('region', { name: 'Terms for Peak product' });
  await expect(terms.getByRole('row', { name: /Feed setting/ })).toHaveText(
    'Feed setting501, 20.0194Detected',
    { timeout: 20_000 }
  );
  await expect(effects.getByText(/on 2 df · 4 independent values from 4 runs used/)).toBeVisible();
}

async function saveEffects(page: Page, study: { id: string }, title: string) {
  await page.goto(`/experiments/${study.id}`);
  await page.getByRole('tab', { name: 'Results', exact: true }).click();
  await page.getByRole('tab', { name: 'Effects', exact: true }).click();
  await expectFit(page);

  await page.getByRole('button', { name: 'Save as artifact', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Save as artifact' });
  await dialog.getByRole('textbox', { name: 'Title', exact: true }).fill(title);
  await dialog.getByRole('button', { name: 'Save artifact', exact: true }).click();
  await expect(dialog.getByRole('status')).toContainText('Saved and prepared.', {
    timeout: 20_000,
  });
  return dialog;
}

test('saves a computed Effects fit and reopens it from Artifacts after reload', async ({
  page,
  replicatedStudy,
}) => {
  const title = `Feed effects ${randomUUID().slice(0, 8)}`;
  await saveEffects(page, replicatedStudy, title);

  await page.reload();
  await page
    .locator('[data-sidebar="sidebar"]')
    .getByRole('link', { name: 'Artifacts', exact: true })
    .click();
  await expect(page.getByRole('heading', { level: 1, name: 'Artifacts' })).toBeVisible();
  await page.getByRole('link', { name: title, exact: true }).click();
  const heading = page.getByRole('heading', { level: 1, name: title, exact: true });
  await expect(heading).toBeVisible();
  await expectFit(page);

  await page.reload();
  await expect(heading).toBeVisible();
  await expectFit(page);
});

test('publishes a board holding a saved artifact and rereads the report after reload', async ({
  page,
  replicatedStudy,
}) => {
  const suffix = randomUUID().slice(0, 8);
  const board = `Feed review ${suffix}`;
  const artifact = `Feed effects ${suffix}`;
  await page.goto('/boards');
  await page.getByRole('button', { name: 'New board' }).click();
  const creation = page.getByRole('dialog', { name: 'New board' });
  await creation.getByRole('textbox', { name: 'Title' }).fill(board);
  await creation.getByRole('button', { name: 'Create board' }).click();
  await expect(page.getByRole('heading', { level: 1, name: board, exact: true })).toBeVisible();

  const saved = await saveEffects(page, replicatedStudy, artifact);
  await saved.getByRole('combobox', { name: 'Add to board' }).click();
  await page.getByRole('option', { name: board, exact: true }).click();
  await saved.getByRole('button', { name: 'Add to board', exact: true }).click();
  await saved.getByRole('link', { name: 'Open it', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: board, exact: true })).toBeVisible();
  await page.reload();
  await expectFit(page);

  await page.getByRole('button', { name: 'Publish', exact: true }).click();
  const publication = page.getByRole('dialog', { name: `Publish ${board}` });
  await expectFit(publication.getByRole('listitem', { name: artifact, exact: true }));
  await publication.getByRole('checkbox', { name: /^I have reviewed/ }).check();
  await publication.getByRole('button', { name: 'Publish', exact: true }).click();
  await expect(publication.getByText('Published to Reports.')).toBeVisible();

  await page.reload();
  await page
    .locator('[data-sidebar="sidebar"]')
    .getByRole('link', { name: 'Reports', exact: true })
    .click();
  await expect(page.getByRole('heading', { level: 1, name: 'Reports' })).toBeVisible();
  await page.getByRole('link', { name: `${board} · edition 1`, exact: true }).click();
  const edition = page.getByRole('article', { name: 'Frozen edition' });
  await expectFit(edition.getByRole('region', { name: artifact, exact: true }));

  await page.reload();
  await expect(page.getByRole('heading', { level: 1, name: board, exact: true })).toBeVisible();
  await expectFit(edition.getByRole('region', { name: artifact, exact: true }));
});

test('keeps an invalidated point after the source is reprocessed and the page reloads', async ({
  page,
  workspace,
  workspaceSlug,
}) => {
  const [run] = await uploadRuns(workspaceSlug);
  await expectIngested(workspace, run);
  await page.goto(`/runs/${run.id}`);
  await page.getByRole('tab', { name: 'Quality', exact: true }).click();
  await expect(page.getByText('No flagged points')).toBeVisible();
  await page.setViewportSize({ width: 1024, height: 768 });
  const apply = page.getByRole('button', { name: 'Apply', exact: true });
  await apply.waitFor();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
    .toBeLessThanOrEqual(1);

  await page.getByRole('combobox', { name: 'Action', exact: true }).click();
  await page.getByRole('option', { name: 'Mark invalid', exact: true }).click();
  await page.getByRole('combobox', { name: 'Metric', exact: true }).click();
  await page.getByRole('option').first().click();
  await page.getByLabel('From (h)', { exact: true }).fill('1');
  await page.getByLabel('To (h)', { exact: true }).fill('1');
  await expect(page.getByText('1 measurement selected')).toBeVisible();
  await page.getByRole('textbox', { name: 'Reason', exact: true }).fill('Bubble on the probe');
  await page.getByRole('radio', { name: 'Correction', exact: true }).click();
  await apply.click();
  await expect(page.getByText('Curation action applied.')).toBeVisible();

  const flagged = page.getByRole('table', { name: 'Flagged points' }).getByRole('row');
  const invalidated = flagged.filter({ hasText: 'Mark invalid · Bubble on the probe' });
  await expect(invalidated).toHaveCount(1);

  await page.getByRole('tab', { name: /^Mappings\b/ }).click();
  await page.getByRole('combobox', { name: 'Unit for OD 600' }).click();
  await page.getByRole('option').first().click();
  await page.getByRole('button', { name: 'Confirm and reprocess', exact: true }).click();
  const reprocess = page.getByRole('dialog', { name: 'Reprocess source' });
  await reprocess.getByRole('radio', { name: 'Correction', exact: true }).click();
  await reprocess.getByRole('button', { name: 'Reprocess', exact: true }).click();
  await expect(page.getByText('OD 600 confirmed. Reprocessing the source.')).toBeVisible();
  await expectIngested(workspace, run, 2);

  await page.reload();
  const mapping = page.getByRole('row').filter({ hasText: 'OD 600' });
  await expect(mapping.getByText('Confirmed', { exact: true })).toBeVisible();
  await page.getByRole('tab', { name: 'Quality', exact: true }).click();
  await expect(invalidated).toHaveCount(1);
  const action = page.getByRole('row').filter({ hasText: /^Mark invalid/ });
  await expect(action.getByText('Completed', { exact: true })).toBeVisible();
});
