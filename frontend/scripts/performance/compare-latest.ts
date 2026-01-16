#!/usr/bin/env tsx

import fs from 'node:fs';
import path from 'node:path';
import type {
  PageComparison,
  PageTestResultWithMetrics,
  PerformanceComparisonData,
  PerformanceDifference,
} from './types.js';

interface VersionInfo {
  branch: string;
  commit: string;
  layoutChecksum: string;
  errorBoundaryExists: boolean;
}

interface PerformanceResultWithVersion {
  version?: VersionInfo;
  timestamp?: string;
  results: PageTestResultWithMetrics[];
}

function loadLatestPerformanceData(): {
  mainData: PageTestResultWithMetrics[];
  errorBoundariesData: PageTestResultWithMetrics[];
  mainFile: string;
  errorBoundariesFile: string;
  mainVersion?: VersionInfo;
  errorBoundariesVersion?: VersionInfo;
} {
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');

  if (!fs.existsSync(resultsDir)) {
    console.error('❌ Results directory not found. Please run performance tests first.');
    process.exit(1);
  }

  const files = fs
    .readdirSync(resultsDir)
    .filter((f) => f.endsWith('.json') && !f.includes('comparison'));

  // Find latest main and error-boundaries files by modification time
  const mainFiles = files
    .filter((f) => f.includes('main'))
    .map((f) => ({ name: f, time: fs.statSync(path.join(resultsDir, f)).mtime }))
    .sort((a, b) => b.time.getTime() - a.time.getTime())
    .map((f) => f.name);

  const errorBoundariesFiles = files
    .filter((f) => f.includes('error-boundaries') || f.includes('feat-error-boundaries'))
    .map((f) => ({ name: f, time: fs.statSync(path.join(resultsDir, f)).mtime }))
    .sort((a, b) => b.time.getTime() - a.time.getTime())
    .map((f) => f.name);

  if (mainFiles.length === 0 || errorBoundariesFiles.length === 0) {
    console.error('❌ Could not find both main and error-boundaries performance result files');
    console.log('Available files:', files);
    console.log('\nMain files found:', mainFiles);
    console.log('Error-boundaries files found:', errorBoundariesFiles);
    process.exit(1);
  }

  const latestMainFile = mainFiles[0];
  const latestErrorBoundariesFile = errorBoundariesFiles[0];

  console.log(`📁 Loading latest main: ${latestMainFile}`);
  console.log(`📁 Loading latest error-boundaries: ${latestErrorBoundariesFile}`);

  const mainFileData: PerformanceResultWithVersion = JSON.parse(
    fs.readFileSync(path.join(resultsDir, latestMainFile), 'utf8')
  );
  const errorBoundariesFileData: PerformanceResultWithVersion = JSON.parse(
    fs.readFileSync(path.join(resultsDir, latestErrorBoundariesFile), 'utf8')
  );

  // Handle both new format (with version) and legacy format (just array)
  const mainData = Array.isArray(mainFileData) ? mainFileData : mainFileData.results;
  const errorBoundariesData = Array.isArray(errorBoundariesFileData)
    ? errorBoundariesFileData
    : errorBoundariesFileData.results;

  const mainVersion = Array.isArray(mainFileData) ? undefined : mainFileData.version;
  const errorBoundariesVersion = Array.isArray(errorBoundariesFileData)
    ? undefined
    : errorBoundariesFileData.version;

  return {
    mainData,
    errorBoundariesData,
    mainFile: latestMainFile,
    errorBoundariesFile: latestErrorBoundariesFile,
    mainVersion,
    errorBoundariesVersion,
  };
}

function calculateDifference(before: number, after: number): PerformanceDifference {
  const diff = after - before;
  const percentChange = ((diff / before) * 100).toFixed(1);
  const sign = diff > 0 ? '+' : '';
  return {
    absolute: diff,
    percent: percentChange,
    formatted: `${sign}${diff}ms (${sign}${percentChange}%)`,
  };
}

export function generateLatestComparison(): void {
  const {
    mainData,
    errorBoundariesData,
    mainFile,
    errorBoundariesFile,
    mainVersion,
    errorBoundariesVersion,
  } = loadLatestPerformanceData();

  console.log('\n🔍 LATEST PERFORMANCE COMPARISON ANALYSIS');
  console.log('='.repeat(60));
  console.log(`📋 Main Branch: ${mainFile}`);
  if (mainVersion) {
    console.log(`   🌿 Branch: ${mainVersion.branch} (${mainVersion.commit})`);
    console.log(
      `   🛡️  Error Boundaries: ${mainVersion.errorBoundaryExists ? '✅ Present' : '❌ Missing'}`
    );
  } else {
    console.log(`   ⚠️  WARNING: No version information found in main branch results`);
    console.log(`   This may indicate the test was run with an older version of the test runner`);
  }
  console.log(`📋 Error-Boundaries: ${errorBoundariesFile}`);
  if (errorBoundariesVersion) {
    console.log(
      `   🌿 Branch: ${errorBoundariesVersion.branch} (${errorBoundariesVersion.commit})`
    );
    console.log(
      `   🛡️  Error Boundaries: ${errorBoundariesVersion.errorBoundaryExists ? '✅ Present' : '❌ Missing'}`
    );
  } else {
    console.log(`   ⚠️  WARNING: No version information found in error-boundaries results`);
  }

  // Enhanced verification warnings
  console.log('\n🔍 VERIFICATION CHECKS:');
  console.log('-'.repeat(40));

  if (mainVersion && errorBoundariesVersion) {
    // Check if branches are correctly named
    if (mainVersion.branch !== 'main') {
      console.log(`⚠️  Main file contains branch: ${mainVersion.branch} (expected: main)`);
    } else {
      console.log(`✅ Main branch correctly identified`);
    }

    if (!errorBoundariesVersion.branch.includes('error-boundaries')) {
      console.log(
        `⚠️  Error-boundaries file contains branch: ${errorBoundariesVersion.branch} (expected: *error-boundaries*)`
      );
    } else {
      console.log(`✅ Error-boundaries branch correctly identified`);
    }

    // Check error boundary implementation
    if (mainVersion.errorBoundaryExists === errorBoundariesVersion.errorBoundaryExists) {
      console.log(
        `⚠️  Both versions have same error boundary status (${mainVersion.errorBoundaryExists ? 'present' : 'missing'})`
      );
      console.log(`   This may indicate an issue with the test setup`);
    } else {
      console.log(`✅ Error boundary status differs between versions as expected`);
    }

    // Check if commits are different (they should be for meaningful comparison)
    if (mainVersion.commit === errorBoundariesVersion.commit) {
      console.log(`⚠️  Both versions have the same commit (${mainVersion.commit})`);
      console.log(`   This may indicate testing the same code twice`);
    } else {
      console.log(
        `✅ Different commits being compared: ${mainVersion.commit} vs ${errorBoundariesVersion.commit}`
      );
    }
  } else {
    console.log(`❌ Missing version information - cannot perform full verification`);
    if (!mainVersion) console.log(`   Main branch results missing version info`);
    if (!errorBoundariesVersion) console.log(`   Error-boundaries results missing version info`);
    console.log(`   Consider re-running tests with updated test runner`);
  }

  console.log('='.repeat(60));

  const comparison: PageComparison[] = [];
  let totalMainTime = 0;
  let totalErrorBoundariesTime = 0;

  console.log('\n📊 PAGE-BY-PAGE COMPARISON:');
  console.log('-'.repeat(80));
  console.log(
    'Page'.padEnd(25) + 'Main'.padEnd(12) + 'Error-Boundaries'.padEnd(18) + 'Difference'.padEnd(20)
  );
  console.log('-'.repeat(80));

  mainData.forEach((mainPage) => {
    const errorBoundariesPage = errorBoundariesData.find((p) => p.url === mainPage.url);
    if (errorBoundariesPage && !mainPage.error && !errorBoundariesPage.error) {
      const diff = calculateDifference(mainPage.totalLoadTime, errorBoundariesPage.totalLoadTime);

      const pageName = mainPage.url.replace('http://localhost:3100', '') || '/';
      console.log(
        pageName.padEnd(25) +
          `${mainPage.totalLoadTime}ms`.padEnd(12) +
          `${errorBoundariesPage.totalLoadTime}ms`.padEnd(18) +
          diff.formatted.padEnd(20)
      );

      comparison.push({
        page: pageName,
        before: mainPage.totalLoadTime,
        after: errorBoundariesPage.totalLoadTime,
        difference: diff,
      });

      totalMainTime += mainPage.totalLoadTime;
      totalErrorBoundariesTime += errorBoundariesPage.totalLoadTime;
    }
  });

  if (comparison.length === 0) {
    console.log('❌ No matching pages found for comparison');
    return;
  }

  console.log('-'.repeat(80));
  const totalDiff = calculateDifference(totalMainTime, totalErrorBoundariesTime);
  console.log(
    'TOTAL'.padEnd(25) +
      `${totalMainTime}ms`.padEnd(12) +
      `${totalErrorBoundariesTime}ms`.padEnd(18) +
      totalDiff.formatted.padEnd(20)
  );

  const avgMain = Math.round(totalMainTime / comparison.length);
  const avgErrorBoundaries = Math.round(totalErrorBoundariesTime / comparison.length);
  const avgDiff = calculateDifference(avgMain, avgErrorBoundaries);

  console.log(
    'AVERAGE'.padEnd(25) +
      `${avgMain}ms`.padEnd(12) +
      `${avgErrorBoundaries}ms`.padEnd(18) +
      avgDiff.formatted.padEnd(20)
  );

  console.log('\n🎯 KEY INSIGHTS:');
  console.log('='.repeat(50));

  const worstRegression = comparison.reduce((worst, current) =>
    current.difference.absolute > worst.difference.absolute ? current : worst
  );

  const bestImprovement = comparison.reduce((best, current) =>
    current.difference.absolute < best.difference.absolute ? current : best
  );

  console.log(
    `📈 Worst regression: ${worstRegression.page} (${worstRegression.difference.formatted})`
  );
  console.log(
    `📉 Best improvement: ${bestImprovement.page} (${bestImprovement.difference.formatted})`
  );

  const regressions = comparison.filter((c) => c.difference.absolute > 0);
  const improvements = comparison.filter((c) => c.difference.absolute < 0);

  console.log(`🔴 Pages with performance regression: ${regressions.length}/${comparison.length}`);
  console.log(`🟢 Pages with performance improvement: ${improvements.length}/${comparison.length}`);

  if (totalDiff.absolute > 0) {
    console.log(
      `\n⚠️  OVERALL IMPACT: Error boundaries added ${totalDiff.absolute}ms (${totalDiff.percent}%) to total load time`
    );
  } else {
    console.log(
      `\n✅ OVERALL IMPACT: Error boundaries improved total load time by ${Math.abs(totalDiff.absolute)}ms (${Math.abs(parseFloat(totalDiff.percent))}%)`
    );
  }

  console.log(`📊 Average page load time difference: ${avgDiff.formatted}`);

  // Save detailed comparison to file
  const comparisonData: PerformanceComparisonData = {
    summary: {
      totalBefore: totalMainTime,
      totalAfter: totalErrorBoundariesTime,
      totalDifference: totalDiff,
      averageBefore: avgMain,
      averageAfter: avgErrorBoundaries,
      averageDifference: avgDiff,
      pagesWithRegression: regressions.length,
      pagesWithImprovement: improvements.length,
      totalPages: comparison.length,
    },
    pageComparisons: comparison,
    worstRegression,
    bestImprovement,
  };

  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  const comparisonFile = `performance-latest-comparison-${timestamp}.json`;
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
  const filepath = path.join(resultsDir, comparisonFile);

  fs.writeFileSync(filepath, JSON.stringify(comparisonData, null, 2));

  console.log(`\n📝 Detailed comparison saved to: ${filepath}`);
}

function main(): void {
  console.log('🔍 Latest Performance Comparison');
  console.log('='.repeat(50));

  try {
    generateLatestComparison();
  } catch (error) {
    console.error('❌ Performance comparison failed:', error);
    process.exit(1);
  }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main();
}
