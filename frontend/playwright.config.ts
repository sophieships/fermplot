import { defineConfig } from '@playwright/test';

const frontendOrigin = process.env.BROWSER_FRONTEND_ORIGIN;
const backendOrigin = process.env.BACKEND_URL;
const gracefulShutdown = { signal: 'SIGTERM', timeout: 5_000 } as const;

if (frontendOrigin && backendOrigin) {
  // Playwright runs server teardown on SIGINT, and its exit hook covers startup and teardown gaps.
  process.on('SIGTERM', () => {
    if (!process.emit('SIGINT')) process.exit(143);
  });
}

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  failOnFlakyTests: Boolean(process.env.CI),
  reporter: 'list',
  use: {
    baseURL: frontendOrigin,
    browserName: 'chromium',
    trace: 'on-first-retry',
  },
  webServer:
    frontendOrigin && backendOrigin
      ? [
          {
            name: 'Backend',
            cwd: '../backend',
            command:
              'exec uv run python -m uvicorn app.main:app --host 127.0.0.1 --port "$BROWSER_BACKEND_PORT" --no-access-log',
            gracefulShutdown,
            url: `${backendOrigin}/health`,
          },
          {
            name: 'Frontend',
            command: `
              CI_ENV_READY=1 make --no-print-directory -C .. ci-frontend-build &&
              exec node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port "$BROWSER_FRONTEND_PORT" --strictPort
            `,
            gracefulShutdown,
            url: `${frontendOrigin}/login`,
            stdout: 'pipe',
            timeout: 360_000,
          },
        ]
      : undefined,
});
