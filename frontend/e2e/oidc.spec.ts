import { expect, type Page, test } from '@playwright/test';
import { principalFixture } from '../src/__tests__/fixtures/principal';

async function institution(page: Page, session: 'anonymous' | 'expired' | 'demo' = 'anonymous') {
  const principal = principalFixture({ demo: session === 'demo' });
  let signedIn = principal.demo;
  await page.route('**/api/auth/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    switch (path) {
      case '/api/auth/mode':
        return route.fulfill({ json: { mode: 'jwt', oidc: 'enabled' } });
      case '/api/auth/demo':
        return route.fulfill({ json: { available: false } });
      case '/api/auth/invite':
        return route.fulfill({ json: principal });
      case '/api/auth/password-reset':
        return route.fulfill({ status: 400, json: { detail: 'Invalid link' } });
      case '/api/auth/accept-invite':
      case '/api/auth/refresh':
        signedIn = true;
        return route.fulfill({ json: principal });
      case '/api/auth/me': {
        const detail = session === 'expired' ? 'Invalid session token' : 'Missing session token';
        return route.fulfill(signedIn ? { json: principal } : { status: 401, json: { detail } });
      }
      case '/api/auth/oidc/start':
        return route.fulfill({ status: 204 });
      default:
        throw new Error(`Unexpected auth route ${path}`);
    }
  });
}

async function openTokenPage(page: Page, path: string) {
  // Mirror the referrer policy nginx adds to direct requests for token documents.
  await page.route(`**${path}?*`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      headers: { ...response.headers(), 'referrer-policy': 'no-referrer' },
    });
  });
  await page.goto(`${path}?token=sample`);
}

async function expectStart(page: Page, link: boolean) {
  const origin = new URL(page.url()).origin;
  const request = page.waitForRequest('**/api/auth/oidc/start*');
  const action = link
    ? page.getByRole('menuitem', { name: 'Link institution account' })
    : page.getByRole('button', { name: 'Sign in with your institution' });
  await action.click();
  expect((await request).method()).toBe('POST');
  expect((await request).headers().origin).toBe(origin);
  expect(new URL((await request).url()).search).toBe(link ? '?link=true' : '');
}

test('linking after invitation acceptance sends the site origin', async ({ page }) => {
  await institution(page);
  await openTokenPage(page, '/invite/accept');
  for (const label of ['Password', 'Confirm password']) {
    await page.getByLabel(label, { exact: true }).fill('a-long-sample-password');
  }
  await page.getByRole('button', { name: 'Set password and sign in' }).click();
  await expect(page.getByText('No workspace yet')).toBeVisible();
  await page.getByRole('button', { name: /ada@example.com/ }).click();
  await expectStart(page, true);
});

test('returning from reset to sign in sends the site origin', async ({ page }) => {
  await institution(page);
  await openTokenPage(page, '/reset-password');
  await page.getByRole('link', { name: 'Back to sign in' }).click();
  await expectStart(page, false);
});

test('an existing demo does not redirect away from institutional sign-in', async ({ page }) => {
  await institution(page, 'demo');
  await page.goto('/login');
  await expectStart(page, false);
});

for (const result of ['linked', 'failed']) {
  test(`refresh restores the ${result} linking result after the provider visit`, async ({
    page,
  }) => {
    await institution(page, 'expired');
    await page.goto(`/login?oidc=${result}`);
    const notice =
      result === 'linked' ? 'Institution account linked.' : 'Could not link your account.';
    await expect(page.getByText(notice, { exact: false })).toBeVisible();
    await expect(page).toHaveURL(/\/runs$/);
  });
}
