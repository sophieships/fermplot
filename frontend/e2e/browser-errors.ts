import {
  test as base,
  type ConsoleMessage,
  expect,
  type Request,
  type Response,
} from '@playwright/test';

type ExpectedResponse = { url: string; status: number };
type ExpectResponseDuring = <T>(
  step: string,
  path: string,
  status: number,
  action: () => Promise<T>,
  times?: number
) => Promise<T>;

async function isMissingGasSource(response: Response): Promise<boolean> {
  if (
    response.status() !== 422 ||
    response.request().method() !== 'GET' ||
    !/^\/api\/runs\/[^/]+\/gas-series$/.test(new URL(response.url()).pathname)
  ) {
    return false;
  }
  const body: { detail?: { code?: string } } | null = await response.json().catch(() => null);
  return body?.detail?.code === 'gas_source_missing';
}

export const test = base.extend<{ expectResponseDuring: ExpectResponseDuring }>({
  expectResponseDuring: [
    async ({ page, baseURL }, use) => {
      const consoleErrors: ConsoleMessage[] = [];
      const pageErrors: Error[] = [];
      const failedResponses: string[] = [];
      const responseChecks: Promise<void>[] = [];
      const expectedRequests = new Map<Request, number>();
      const expectedResponses: ExpectedResponse[] = [];
      let expected: (ExpectedResponse & { remaining: number }) | undefined;

      // Chromium does not log a refused `new Function` that the page catches.
      await page.addInitScript(() => {
        document.addEventListener('securitypolicyviolation', (event) => {
          console.error(`CSP refused ${event.effectiveDirective} for ${event.blockedURI}`);
        });
      });
      page.on('console', (message) => {
        if (message.type() === 'error') consoleErrors.push(message);
      });
      page.on('pageerror', (error) => pageErrors.push(error));
      page.on('request', (request) => {
        if (expected && request.method() === 'GET' && request.url() === expected.url) {
          expectedRequests.set(request, expected.status);
          expected.remaining -= 1;
          if (expected.remaining === 0) expected = undefined;
        }
      });
      page.on('response', (response) => {
        const status = response.status();
        if (status < 400) return;
        if (expectedRequests.get(response.request()) === status) {
          expectedResponses.push({ url: response.url(), status });
          return;
        }
        responseChecks.push(
          isMissingGasSource(response).then((missing) => {
            if (missing) expectedResponses.push({ url: response.url(), status });
            else
              failedResponses.push(
                `${response.request().method()} ${response.url()} returned ${status}`
              );
          })
        );
      });

      await use((step, path, status, action, times = 1) =>
        base.step(step, async () => {
          expected = { url: new URL(path, baseURL).href, status, remaining: times };
          try {
            return await action();
          } finally {
            expected = undefined;
          }
        })
      );

      await Promise.all(responseChecks);
      const unexpectedConsole = [];
      for (const message of consoleErrors) {
        const { url } = message.location();
        // Chromium's resource diagnostics have no console-call arguments.
        const resourceError =
          /^Failed to load resource: the server responded with a status of (\d{3})(?: \(.*\))?$/.exec(
            message.text()
          );
        const allowed =
          message.args().length === 0 && resourceError
            ? expectedResponses.findIndex(
                (response) => response.url === url && response.status === Number(resourceError[1])
              )
            : -1;
        if (allowed >= 0) expectedResponses.splice(allowed, 1);
        else unexpectedConsole.push(`${url} ${message.text()}`);
      }
      expect.soft(unexpectedConsole, 'browser console errors').toEqual([]);
      expect.soft(failedResponses, 'unexpected browser HTTP failures').toEqual([]);
      expect(pageErrors, 'uncaught browser errors').toEqual([]);
    },
    { auto: true },
  ],
});
