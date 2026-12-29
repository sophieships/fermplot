import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';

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

// The rule has no baseline, so not even --prune accepts a way around it.
const mockRule = 'fermplot/no-internal-module-mock';
const suppressedMocks = Object.keys(suppressions).filter((path) => mockRule in suppressions[path]);
if (suppressedMocks.length) {
  console.error(`eslint-suppressions.json may not suppress ${mockRule}: ${suppressedMocks.join(', ')}`);
  process.exit(1);
}

// A whole `eslint-disable` comment, or `eslint rule: off`, which turns a rule off as well.
const directive = /\/\/[ \t]*eslint[-\s].*|\/\*\s*eslint[-\s][^]*?\*\//g;
const disabledMocks = readdirSync(new URL('src', frontend), { recursive: true })
  .filter((path) => /\.tsx?$/.test(path))
  .map((path) => `src/${path}`)
  .filter((path) =>
    readFileSync(new URL(path, frontend), 'utf8')
      .match(directive)
      ?.some((comment) => comment.includes(mockRule))
  );
if (disabledMocks.length) {
  console.error(`ESLint comments may not configure ${mockRule}: ${disabledMocks.join(', ')}`);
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
