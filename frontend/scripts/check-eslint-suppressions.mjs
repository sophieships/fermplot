import { existsSync, readFileSync, writeFileSync } from 'node:fs';

const frontend = new URL('../', import.meta.url);
const suppressionsFile = new URL('eslint-suppressions.json', frontend);
const metricsFile = new URL('../scripts/metrics-baseline.json', frontend);
const metric = 'frontend.response_schema_suppressions';
const rule = 'fermplot/no-handwritten-response-schema';
const prune = process.argv[2] === '--prune';
const suppressions = JSON.parse(readFileSync(suppressionsFile, 'utf8'));
const metrics = readFileSync(metricsFile, 'utf8');
const recorded = JSON.parse(metrics).metrics[metric];
if (!Number.isSafeInteger(recorded)) throw new Error(`Missing or invalid metric ${metric}.`);

const missingPaths = Object.keys(suppressions).filter(
  (path) => !existsSync(new URL(path, frontend))
);
if (missingPaths.length && !prune) {
  console.error(`ESLint suppressions name deleted files: ${missingPaths.join(', ')}`);
  console.error('Run bun run lint:prune-suppressions.');
  process.exit(1);
}

for (const path of missingPaths) delete suppressions[path];
const count = Object.values(suppressions).reduce(
  (total, rules) => total + (rules[rule]?.count ?? 0),
  0
);

if (count > recorded) {
  console.error(`${metric} increased from ${recorded} to ${count}. Fix the new response schemas.`);
  process.exit(1);
}
if (count < recorded && !prune) {
  console.error(`${metric} fell from ${recorded} to ${count}. Run bun run lint:prune-suppressions.`);
  process.exit(1);
}

if (missingPaths.length) writeFileSync(suppressionsFile, JSON.stringify(suppressions, null, 2));
if (count < recorded) {
  // JSON serialization normalizes the numeric spelling of unrelated metrics.
  const metricEntry = new RegExp(`("${metric.replaceAll('.', '\\.')}"\\s*:\\s*)[\\d.eE+-]+`);
  const updated = metrics.replace(metricEntry, (_, key) => `${key}${count}`);
  if (JSON.parse(updated).metrics[metric] !== count) throw new Error(`Could not update ${metric}.`);
  writeFileSync(metricsFile, updated);
  console.log(`${metric}: ${recorded} -> ${count}`);
}
