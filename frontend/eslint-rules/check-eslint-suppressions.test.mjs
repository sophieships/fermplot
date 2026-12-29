import { spawnSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, it, onTestFinished } from 'vitest';

const frontend = fileURLToPath(new URL('../', import.meta.url));
const script = 'scripts/check-eslint-suppressions.mjs';
const path = 'src/a.test.ts';

/** Runs the real script in a copy of the layout it reads, with `rules` suppressed for one file. */
function check(rules, ...args) {
  const root = mkdtempSync(join(tmpdir(), 'suppressions-'));
  onTestFinished(() => rmSync(root, { recursive: true }));
  const copy = join(root, 'frontend');
  for (const file of [script, 'eslint-rules/internal-mock-allowlist.mjs'])
    cpSync(join(frontend, file), join(copy, file));
  mkdirSync(join(copy, 'src'));
  writeFileSync(join(copy, path), '');
  writeFileSync(join(copy, 'internal-mock-allowlist.txt'), `${path} 1\n`);
  mkdirSync(join(root, 'scripts'));
  const metrics = {
    'frontend.response_schema_suppressions': 0,
    'frontend.set_state_in_effect_suppressions': 1,
    'frontend.no_restyle_suppressions': 0,
    'frontend.helper_text_suppressions': 0,
  };
  writeFileSync(join(root, 'scripts/metrics-baseline.json'), JSON.stringify({ metrics }));
  const suppressionsFile = join(copy, 'eslint-suppressions.json');
  const suppressions = JSON.stringify({ [path]: rules });
  writeFileSync(suppressionsFile, suppressions);
  const { status, stderr } = spawnSync(process.execPath, [join(copy, script), ...args], {
    encoding: 'utf8',
  });
  expect(readFileSync(suppressionsFile, 'utf8')).toBe(suppressions);
  return { status, stderr };
}

const recorded = { 'react-hooks/set-state-in-effect': { count: 1 } };

it.each([[[]], [['--prune']]])('refuses a suppressed internal mock with arguments %j', (args) => {
  expect(check(recorded, ...args)).toEqual({ status: 0, stderr: '' });

  const { status, stderr } = check(
    { ...recorded, 'fermplot/no-internal-module-mock': { count: 1 } },
    ...args
  );
  expect(status).toBe(1);
  expect(stderr).toContain(`may not suppress fermplot/no-internal-module-mock: ${path}`);
  expect(stderr).toContain('frontend/internal-mock-allowlist.txt');
});
