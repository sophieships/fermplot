import { lstatSync, mkdirSync, symlinkSync } from 'node:fs';
import path from 'node:path';

const TEMP_DIR = '.stryker-tmp';
const concurrency = Number(process.env.STRYKER_CONCURRENCY);

function reportFile() {
  const file = process.env.STRYKER_JSON_OUT;
  if (!file) throw new Error('STRYKER_JSON_OUT must name the mutation.json output path');
  return file;
}

// Tests read fixtures four or five levels up from their own directory (`docs/`, `backend/`);
// the sandbox sits one level deeper than `frontend/`, so those paths resolve under TEMP_DIR.
function linkSharedFixtures() {
  mkdirSync(TEMP_DIR, { recursive: true });
  for (const shared of ['docs', 'backend']) {
    const link = path.join(TEMP_DIR, shared);
    if (!lstatSync(link, { throwIfNoEntry: false })) symlinkSync(path.join('..', '..', shared), link);
  }
}

// Getters: knip imports this file to find the runner plugin, and must not need the env var or
// create the links; Stryker reads every option when it starts.
const config = {
  plugins: ['@stryker-mutator/vitest-runner'],
  testRunner: 'vitest',
  // Tests set process.env.TZ, which a worker thread keeps to itself; Vitest's own runs use forks.
  vitest: { configFile: 'vitest.config.ts', pool: 'forks' },
  coverageAnalysis: 'perTest',
  ignoreStatic: true,
  incremental: false,
  // Stryker counts a timeout as a kill, so a load-induced one would hide a surviving mutant.
  timeoutMS: 20_000,
  reporters: ['json', 'html'],
  get jsonReporter() {
    return { fileName: reportFile() };
  },
  get htmlReporter() {
    return { fileName: path.join(path.dirname(reportFile()), 'mutation.html') };
  },
  get tempDirName() {
    linkSharedFixtures();
    return TEMP_DIR;
  },
  thresholds: { high: 0, low: 0, break: null },
  ...(concurrency > 0 ? { concurrency } : {}),
};

export default config;
