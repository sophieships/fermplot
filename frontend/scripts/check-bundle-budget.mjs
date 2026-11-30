import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';

const budgetFile = 'bundle-budget.json';
const manifest = JSON.parse(readFileSync('dist/.vite/manifest.json', 'utf8'));
const entryKey = Object.keys(manifest).find((key) => manifest[key].isEntry);
const gzipBytes = new Map();

function staticFiles(key, files = new Set()) {
  const chunk = manifest[key];
  if (files.has(chunk.file)) return files;
  files.add(chunk.file);
  for (const imported of chunk.imports ?? []) staticFiles(imported, files);
  return files;
}

function size(files) {
  let total = 0;
  for (const file of files) {
    if (!gzipBytes.has(file)) gzipBytes.set(file, gzipSync(readFileSync(`dist/${file}`)).length);
    total += gzipBytes.get(file);
  }
  return total;
}

const measured = { [entryKey]: size(staticFiles(entryKey)) };
for (const route of manifest[entryKey].dynamicImports ?? []) {
  measured[route] = size(staticFiles(route, staticFiles(entryKey)));
}

const budget = JSON.parse(readFileSync(budgetFile, 'utf8'));
if (process.argv[2] === '--update') {
  const routes = Object.fromEntries(Object.entries(measured).sort(([a], [b]) => a.localeCompare(b)));
  writeFileSync(budgetFile, `${JSON.stringify({ ...budget, routes }, null, 2)}\n`);
  process.exit(0);
}

const failures = [];
for (const [route, bytes] of Object.entries(measured)) {
  const recorded = budget.routes[route];
  const limit = Math.round(recorded * (1 + budget.margin));
  const line = `${route}: ${bytes} B gzip, recorded ${recorded ?? 'none'}`;
  console.log(line);
  if (recorded === undefined || bytes > limit) failures.push(line);
}
for (const route of Object.keys(budget.routes)) {
  if (!(route in measured)) failures.push(`${route}: recorded but no longer built`);
}
if (failures.length > 0) {
  console.error(`\nOver the recorded size by more than ${budget.margin * 100}%, or not recorded:`);
  for (const failure of failures) console.error(`  ${failure}`);
  console.error('Shrink the route, or record the new sizes with make frontend-bundle-budget.');
  process.exit(1);
}
