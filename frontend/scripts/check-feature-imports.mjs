import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const baselineFile = 'scripts/fixtures/dependency-cruiser-known-violations.json';
const edgesFile = 'scripts/fixtures/dependency-cruiser-known-edges.txt';
const edgeList = (entries) => entries.map(({ from, to }) => `${from} -> ${to}\n`).sort().join('');
const known = JSON.parse(readFileSync(baselineFile, 'utf8'));
const violations = JSON.parse(
  execFileSync(
    'depcruise',
    [
      '--config',
      fileURLToPath(import.meta.resolve('../.dependency-cruiser-features.cjs')),
      '--ignore-known',
      baselineFile,
      '--output-type',
      'baseline',
      'src/features',
    ],
    { encoding: 'utf8' }
  )
);
const added = violations.filter(({ rule }) => rule.severity === 'error');
if (added.length > 0) {
  for (const { from, to } of added) {
    console.error(`${from} imports ${to}. Import through the target feature's index.ts.`);
  }
  process.exit(1);
}

const prune = process.argv[2] === '--prune';
if (prune) {
  if (violations.length < known.length) {
    for (const { rule } of violations) rule.severity = 'error';
    writeFileSync(baselineFile, `${JSON.stringify(violations, null, 2)}\n`);
  }
  const edges = edgeList(violations);
  if (readFileSync(edgesFile, 'utf8') !== edges) writeFileSync(edgesFile, edges);
} else {
  const baseline = JSON.parse(readFileSync('../scripts/metrics-baseline.json', 'utf8'));
  const count = baseline.metrics['frontend.cross_feature_imports'];
  if (
    violations.length !== known.length ||
    known.length !== count ||
    readFileSync(edgesFile, 'utf8') !== edgeList(known)
  ) {
    console.error('The feature import baseline is out of date. Run make metrics-baseline.');
    process.exit(1);
  }
}
