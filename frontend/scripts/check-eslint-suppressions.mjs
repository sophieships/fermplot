import { existsSync, readFileSync, writeFileSync } from 'node:fs';

const frontend = new URL('../', import.meta.url);
const suppressionsFile = new URL('eslint-suppressions.json', frontend);
const ratchets = [
  {
    file: new URL('../scripts/metrics-baseline.json', frontend),
    rulesByMetric: {
      'frontend.response_schema_suppressions': 'fermplot/no-handwritten-response-schema',
      'frontend.set_state_in_effect_suppressions': 'react-hooks/set-state-in-effect',
      'frontend.no_restyle_suppressions': 'shadcn/no-restyle',
      'frontend.helper_text_suppressions': 'fermplot/no-helper-text',
    },
  },
  {
    file: new URL('eslint-suppression-budgets.json', frontend),
    rulesByMetric: {
      'frontend.internal_module_mock_suppressions': 'fermplot/no-internal-module-mock',
    },
  },
];
const prune = process.argv[2] === '--prune';
const suppressions = JSON.parse(readFileSync(suppressionsFile, 'utf8'));

const missingPaths = Object.keys(suppressions).filter(
  (path) => !existsSync(new URL(path, frontend))
);
if (missingPaths.length && !prune) {
  console.error(`ESLint suppressions name deleted files: ${missingPaths.join(', ')}`);
  console.error('Run bun run lint:prune-suppressions.');
  process.exit(1);
}

for (const path of missingPaths) delete suppressions[path];
const updates = [];
for (const { file, rulesByMetric } of ratchets) {
  const metrics = readFileSync(file, 'utf8');
  const recordedMetrics = JSON.parse(metrics).metrics;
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
  if (updated !== metrics) updates.push([file, updated]);
}

if (missingPaths.length) writeFileSync(suppressionsFile, JSON.stringify(suppressions, null, 2));
for (const [file, updated] of updates) writeFileSync(file, updated);
