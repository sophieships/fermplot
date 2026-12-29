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
function check(rules, args = [], source = '') {
  const root = mkdtempSync(join(tmpdir(), 'suppressions-'));
  onTestFinished(() => rmSync(root, { recursive: true }));
  const copy = join(root, 'frontend');
  cpSync(join(frontend, script), join(copy, script));
  mkdirSync(join(copy, 'src'));
  writeFileSync(join(copy, path), source);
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

const mockRule = 'fermplot/no-internal-module-mock';
const recorded = { 'react-hooks/set-state-in-effect': { count: 1 } };

it.each([[[]], [['--prune']]])('refuses a suppressed internal mock with arguments %j', (args) => {
  expect(check(recorded, args)).toEqual({ status: 0, stderr: '' });

  const { status, stderr } = check(
    { ...recorded, [mockRule]: { count: 1 } },
    args
  );
  expect(status).toBe(1);
  expect(stderr).toContain(`may not suppress ${mockRule}: ${path}`);
});

it.each([
  `// eslint-disable-next-line ${mockRule} -- reason`,
  `vi.mock('@/lib/a'); // eslint-disable-line no-console, ${mockRule}`,
  `/* eslint-disable ${mockRule} */`,
  `/* eslint-disable\n   no-console,\n   ${mockRule} */`,
  `//eslint-disable-next-line ${mockRule}`,
  `/* eslint ${mockRule}: "off" */`,
])('refuses the comment %j', (source) => {
  for (const args of [[], ['--prune']]) {
    const { status, stderr } = check(recorded, args, source);
    expect(status).toBe(1);
    expect(stderr).toContain(`may not configure ${mockRule}: ${path}`);
  }
});

it.each([
  '// eslint-disable-next-line no-console -- reason',
  `// ${mockRule} rejects this mock`,
  `/* eslint-disable no-console */\nconst rule = '${mockRule}';`,
])('accepts the comment %j', (source) => {
  expect(check(recorded, [], source)).toEqual({ status: 0, stderr: '' });
});
