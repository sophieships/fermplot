import { defineConfig } from '@playwright/test';

const frontendOrigin = process.env.BROWSER_FRONTEND_ORIGIN;
const backendOrigin = process.env.BACKEND_URL;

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
              'uv run python -m uvicorn app.main:app --host 127.0.0.1 --port "$BROWSER_BACKEND_PORT" --no-access-log',
            url: `${backendOrigin}/health`,
          },
          {
            name: 'Frontend',
            command: `
              CI_ENV_READY=1 make --no-print-directory -C .. ci-frontend-build &&
              exec node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port "$BROWSER_FRONTEND_PORT" --strictPort
            `,
            url: `${frontendOrigin}/login`,
            stdout: 'pipe',
            timeout: 360_000,
          },
        ]
      : undefined,
});
