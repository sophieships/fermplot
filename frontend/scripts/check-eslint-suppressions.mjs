import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { readAllowlist } from '../eslint-rules/internal-mock-allowlist.mjs';

const frontend = new URL('../', import.meta.url);
const suppressionsFile = new URL('eslint-suppressions.json', frontend);
const metricsFile = new URL('../scripts/metrics-baseline.json', frontend);
const rulesByMetric = {
  'frontend.response_schema_suppressions': 'fermplot/no-handwritten-response-schema',
  'frontend.set_state_in_effect_suppressions': 'react-hooks/set-state-in-effect',
  'frontend.no_restyle_suppressions': 'shadcn/no-restyle',
  'frontend.helper_text_suppressions': 'fermplot/no-helper-text',
};
const prune = process.argv[2] === '--prune';
const suppressions = JSON.parse(readFileSync(suppressionsFile, 'utf8'));
const metrics = readFileSync(metricsFile, 'utf8');
const recordedMetrics = JSON.parse(metrics).metrics;

// ESLint compares the counts, but never visits a file that is gone.
const missingMocks = Object.keys(readAllowlist()).filter(
  (path) => !existsSync(new URL(path, frontend))
);
if (missingMocks.length) {
  console.error(`internal-mock-allowlist.txt names deleted files: ${missingMocks.join(', ')}`);
  process.exit(1);
}

// A suppression would hide a mock from the allowlist, so not even --prune accepts one.
const mockRule = 'fermplot/no-internal-module-mock';
const suppressedMocks = Object.keys(suppressions).filter((path) => mockRule in suppressions[path]);
if (suppressedMocks.length) {
  console.error(`eslint-suppressions.json may not suppress ${mockRule}: ${suppressedMocks.join(', ')}`);
  console.error('Remove the entries. frontend/internal-mock-allowlist.txt is the only baseline.');
  process.exit(1);
}

const missingPaths = Object.keys(suppressions).filter(
  (path) => !existsSync(new URL(path, frontend))
);
if (missingPaths.length && !prune) {
  console.error(`ESLint suppressions name deleted files: ${missingPaths.join(', ')}`);
  console.error('Run bun run lint:prune-suppressions.');
  process.exit(1);
}

for (const path of missingPaths) delete suppressions[path];
let updated = metrics;
for (const [metric, rule] of Object.entries(rulesByMetric)) {
  const recorded = recordedMetrics[metric];
  if (!Number.isSafeInteger(recorded)) throw new Error(`Missing or invalid metric ${metric}.`);
  const count = Object.values(suppressions).reduce(
    (total, rules) => total + (rules[rule]?.count ?? 0),
    0
  );
  if (count > recorded) {
    console.error(`${metric} increased from ${recorded} to ${count}. Fix the new ${rule} reports.`);
    process.exit(1);
  }
  if (count === recorded) continue;
  if (!prune) {
    console.error(`${metric} fell from ${recorded} to ${count}. Run bun run lint:prune-suppressions.`);
    process.exit(1);
  }
  // JSON serialization normalizes the numeric spelling of unrelated metrics.
  const metricEntry = new RegExp(`("${metric.replaceAll('.', '\\.')}"\\s*:\\s*)[\\d.eE+-]+`);
  updated = updated.replace(metricEntry, (_, key) => `${key}${count}`);
  if (JSON.parse(updated).metrics[metric] !== count) throw new Error(`Could not update ${metric}.`);
  console.log(`${metric}: ${recorded} -> ${count}`);
}

if (missingPaths.length) writeFileSync(suppressionsFile, JSON.stringify(suppressions, null, 2));
if (updated !== metrics) writeFileSync(metricsFile, updated);
