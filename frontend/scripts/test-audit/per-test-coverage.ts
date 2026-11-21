import { appendFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import type { RunnerTask, RunnerTestCase, RunnerTestFile, RunnerTestSuite } from 'vitest';
import { afterAll, afterEach, beforeEach, expect } from 'vitest';

interface FileCounters {
  s: Record<string, number>;
  f: Record<string, number>;
  b: Record<string, number[]>;
}

interface Executed {
  units: string[];
  assertions: number;
}

interface Row {
  id: string;
  file: string;
  duration_ms: number;
  state: 'pass' | 'fail' | 'skip';
  assertions: number;
  units: string[];
}

const COVERAGE_STORE_KEY = '__VITEST_COVERAGE__';
const outDir = process.env.TEST_AUDIT_OUT;
if (!outDir) throw new Error('TEST_AUDIT_OUT must name the output directory');

const executed = new Map<string, Executed>();

function coverageStore(): Record<string, FileCounters> {
  const store: unknown = Reflect.get(globalThis, COVERAGE_STORE_KEY);
  return (store ?? {}) as Record<string, FileCounters>;
}

function projectRoot(file: RunnerTestFile): string {
  return file.filepath.slice(0, file.filepath.length - file.name.length);
}

function relative(root: string, file: string): string {
  return path.relative(root, file).split(path.sep).join('/');
}

function isMeasured(file: string): boolean {
  if (!file.startsWith('src/')) return false;
  if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(file)) return false;
  return !file.split('/').some((part) => part === '__tests__' || part === '__mocks__');
}

function zeroCounters(): void {
  for (const counters of Object.values(coverageStore())) {
    for (const key of Object.keys(counters.s)) counters.s[key] = 0;
    for (const key of Object.keys(counters.f)) counters.f[key] = 0;
    for (const paths of Object.values(counters.b)) paths.fill(0);
  }
}

function hitUnits(root: string): string[] {
  const units: string[] = [];
  for (const [absolute, counters] of Object.entries(coverageStore())) {
    const file = relative(root, absolute);
    if (!isMeasured(file)) continue;
    for (const [key, hits] of Object.entries(counters.s))
      if (hits > 0) units.push(`${file}:s:${key}`);
    for (const [key, paths] of Object.entries(counters.b)) {
      paths.forEach((hits, index) => {
        if (hits > 0) units.push(`${file}:b:${key}:${index}`);
      });
    }
    for (const [key, hits] of Object.entries(counters.f))
      if (hits > 0) units.push(`${file}:f:${key}`);
  }
  return units;
}

function testName(test: RunnerTestCase): string {
  const parts = [test.name];
  for (let suite: RunnerTestSuite | undefined = test.suite; suite; suite = suite.suite) {
    if (suite.type === 'suite' && suite !== test.file) parts.unshift(suite.name);
  }
  return parts.join(' > ');
}

function tests(task: RunnerTask): RunnerTestCase[] {
  if (task.type === 'test') return [task];
  return task.tasks.flatMap(tests);
}

function state(test: RunnerTestCase): Row['state'] {
  const value = test.result?.state;
  if (value === 'pass' || value === 'fail') return value;
  return 'skip';
}

beforeEach(() => {
  zeroCounters();
});

afterEach(({ task }) => {
  executed.set(task.id, {
    units: hitUnits(projectRoot(task.file)),
    assertions: expect.getState().assertionCalls,
  });
});

// biome-ignore lint/correctness/noEmptyPattern: Vitest rejects a hook whose first parameter is not a destructuring pattern.
afterAll(({}, suite) => {
  const testFile = suite as RunnerTestFile;
  const file = testFile.name;
  const rows = tests(testFile).map((test): Row => {
    const seen = executed.get(test.id);
    return {
      id: `${file}::${testName(test)}`,
      file,
      duration_ms: test.result?.duration ?? 0,
      state: state(test),
      assertions: seen?.assertions ?? 0,
      units: seen?.units ?? [],
    };
  });
  mkdirSync(outDir, { recursive: true });
  appendFileSync(
    path.join(outDir, `tests-${process.pid}.jsonl`),
    rows.map((row) => `${JSON.stringify(row)}\n`).join('')
  );
});
