import { defineConfig } from '@playwright/test';

const frontendOrigin = process.env.BROWSER_FRONTEND_ORIGIN;
const backendOrigin = process.env.BACKEND_URL;
const pilot = process.env.FERMPLOT_OPEN_RUN_PILOT === '1';
const browserName = pilot ? 'chromium' : (process.env.BROWSER_ENGINE ?? 'chromium');
if (browserName !== 'chromium' && browserName !== 'firefox' && browserName !== 'webkit') {
  throw new Error('Choose chromium, firefox or webkit');
}
const app = pilot ? 'scripts.performance.open_run_server:app' : 'app.main:app';
const gracefulShutdown = { signal: 'SIGTERM', timeout: 5_000 } as const;

if (
  pilot &&
  ![frontendOrigin, backendOrigin].every(
    (origin) => origin && /^http:\/\/127\.0\.0\.1:\d+$/.test(origin)
  )
)
  throw new Error('Run with make perf-smoke');

if (frontendOrigin && backendOrigin) {
  // Playwright runs server teardown on SIGINT, and its exit hook covers startup and teardown gaps.
  process.on('SIGTERM', () => {
    if (!process.emit('SIGINT')) process.exit(143);
  });
}

export default defineConfig({
  testDir: pilot ? './benchmarks' : './e2e',
  outputDir: pilot ? './open-run-results' : './test-results',
  workers: 1,
  timeout: pilot ? 120_000 : 60_000,
  retries: process.env.CI && !pilot ? 1 : 0,
  failOnFlakyTests: Boolean(process.env.CI),
  reporter: 'list',
  use: {
    baseURL: frontendOrigin,
    browserName,
    trace: 'on-first-retry',
    ...(pilot && {
      viewport: { width: 1440, height: 960 },
      deviceScaleFactor: 1,
      colorScheme: 'light' as const,
    }),
  },
  webServer:
    frontendOrigin && backendOrigin
      ? [
          {
            name: 'Backend',
            cwd: '../backend',
            command: `exec uv run python -m uvicorn ${app} --host 127.0.0.1 --port "$BROWSER_BACKEND_PORT" --no-access-log`,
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
