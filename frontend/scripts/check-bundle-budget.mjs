import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';

const budgetFile = 'bundle-budget.json';
const metricsFile = '../scripts/metrics-baseline.json';
const metric = 'frontend.route_js_budget_bytes';
const manifest = JSON.parse(readFileSync('dist/.vite/manifest.json', 'utf8'));
const entryKey = Object.keys(manifest).find((key) => manifest[key].isEntry);
if (!entryKey) throw new Error('No application entry point in dist/.vite/manifest.json.');
const gzipBytes = new Map();

function staticFiles(key, files = new Set()) {
  const chunk = manifest[key];
  if (!chunk) throw new Error(`Missing expected entry "${key}" in dist/.vite/manifest.json.`);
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

// The search budget has always included all shell dialogs and notifications. Count their
// shared dependencies once even when Vite emits them as separate dynamic entries.
const search = 'src/components/modals/search-modal.tsx';
const overlays = new Set(['src/components/modals/workspace-modals.tsx', 'node_modules/sonner/dist/index.mjs']);
const measured = { [entryKey]: size(staticFiles(entryKey)) };
for (const route of manifest[entryKey].dynamicImports ?? []) {
  if (overlays.has(route)) continue;
  const files = staticFiles(route, staticFiles(entryKey));
  if (route === search) {
    for (const overlay of overlays) staticFiles(overlay, files);
  }
  measured[route] = size(files);
}

const budget = JSON.parse(readFileSync(budgetFile, 'utf8'));
const limit = (bytes) => Math.round(bytes * (1 + budget.margin));
const allowed = (routes) => Object.values(routes).reduce((total, bytes) => total + limit(bytes), 0);
const metrics = readFileSync(metricsFile, 'utf8');
if (process.argv[2] === '--update') {
  const routes = Object.fromEntries(Object.entries(measured).sort(([a], [b]) => a.localeCompare(b)));
  writeFileSync(budgetFile, `${JSON.stringify({ ...budget, routes }, null, 2)}\n`);
  // A regex, not JSON.stringify: serialization respells the other metrics' numbers.
  const updated = metrics.replace(new RegExp(`("${metric.replaceAll('.', '\\.')}"\\s*:\\s*)\\d+`), `$1${allowed(routes)}`);
  if (JSON.parse(updated).metrics[metric] !== allowed(routes)) throw new Error(`Could not update ${metric}.`);
  writeFileSync(metricsFile, updated);
  process.exit(0);
}

if (JSON.parse(metrics).metrics[metric] !== allowed(budget.routes)) {
  console.error(`${metric} does not match the bytes ${budgetFile} allows. Run make frontend-bundle-budget.`);
  process.exit(1);
}

const failures = [];
for (const [route, bytes] of Object.entries(measured)) {
  const recorded = budget.routes[route];
  const line = `${route}: ${bytes} B gzip, recorded ${recorded ?? 'none'}`;
  console.log(line);
  if (recorded === undefined || bytes > limit(recorded)) failures.push(line);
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
