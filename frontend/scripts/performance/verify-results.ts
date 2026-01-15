#!/usr/bin/env tsx

import fs from 'node:fs';
import path from 'node:path';

interface VersionInfo {
  branch: string;
  commit: string;
  layoutChecksum: string;
  errorBoundaryExists: boolean;
}

interface PerformanceResult {
  totalLoadTime: number;
  [key: string]: unknown;
}

interface NewFormatData {
  version: VersionInfo;
  timestamp: string;
  results: PerformanceResult[];
}

type LegacyFormatData = PerformanceResult[];

function verifyResults(): void {
  console.log('🔍 VERIFYING PERFORMANCE TEST RESULTS');
  console.log('='.repeat(50));

  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');

  if (!fs.existsSync(resultsDir)) {
    console.error('❌ Results directory not found');
    return;
  }

  const files = fs.readdirSync(resultsDir).filter((f) => f.endsWith('.json'));

  console.log(`📁 Found ${files.length} result files:`);
  console.log('-'.repeat(50));

  files.sort().forEach((file) => {
    const filepath = path.join(resultsDir, file);
    try {
      const data = JSON.parse(fs.readFileSync(filepath, 'utf8'));

      console.log(`\n📄 ${file}`);

      // Check if this is new format with version info
      if ('version' in data && 'results' in data) {
        const newData = data as NewFormatData;
        console.log(`  🌿 Branch: ${newData.version.branch}`);
        console.log(`  📝 Commit: ${newData.version.commit}`);
        console.log(`  🔒 Layout: ${newData.version.layoutChecksum}`);
        console.log(
          `  🛡️  Error Boundaries: ${newData.version.errorBoundaryExists ? '✅ Present' : '❌ Missing'}`
        );
        console.log(`  📊 Pages tested: ${newData.results.length}`);

        const totalTime = newData.results.reduce(
          (sum: number, result: PerformanceResult) => sum + result.totalLoadTime,
          0
        );
        console.log(`  ⏱️  Total load time: ${totalTime}ms`);
      } else {
        // Old format - just array of results
        const legacyData = data as LegacyFormatData;
        console.log(`  ⚠️  Legacy format (no version info)`);
        console.log(`  📊 Pages tested: ${legacyData.length}`);

        const totalTime = legacyData.reduce(
          (sum: number, result: PerformanceResult) => sum + result.totalLoadTime,
          0
        );
        console.log(`  ⏱️  Total load time: ${totalTime}ms`);

        // Try to guess the version from filename
        if (file.includes('main')) {
          console.log(`  🤔 Likely version: main branch (inferred from filename)`);
        } else if (file.includes('error-boundaries')) {
          console.log(`  🤔 Likely version: error-boundaries branch (inferred from filename)`);
        } else if (file.includes('feat-error-boundaries')) {
          console.log(`  🤔 Likely version: feat/error-boundaries branch (inferred from filename)`);
        }
      }
    } catch (error) {
      console.log(`  ❌ Error reading file: ${error}`);
    }
  });

  console.log(`\n${'='.repeat(50)}`);
  console.log('💡 Files without version info were tested before verification was added');
  console.log('🔄 Run fresh tests to get verified version information');
}

if (import.meta.url === `file://${process.argv[1]}`) {
  verifyResults();
}

export { verifyResults };
