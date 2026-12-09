import { expect, test } from '@playwright/test';

test('blocks scripts from other sites', async ({ page }) => {
  const scriptUrl = 'https://scripts.example.test/analytics.js';
  let requested = false;
  await page.route(scriptUrl, async (route) => {
    requested = true;
    await route.fulfill({ contentType: 'text/javascript', body: 'void 0;' });
  });
  expect((await page.goto('/login'))?.ok()).toBe(true);

  await expect(page.addScriptTag({ url: scriptUrl })).rejects.toThrow();
  expect(requested).toBe(false);
});
