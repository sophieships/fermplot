import { resolve } from 'node:path';
import journey from '../../../frontend/playwright.config';

export default {
  ...journey,
  testDir: '.',
  testMatch: 'lab.spec.mjs',
  outputDir: resolve(process.env.LAB_SCRATCH!, 'playwright'),
  retries: 0,
  timeout: 300_000,
  webServer: journey.webServer?.map((server) => ({
    ...server,
    timeout: 360_000,
    cwd: resolve(process.cwd(), server.cwd ?? '.'),
  })),
};
