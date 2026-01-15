import fs from 'node:fs';
import path from 'node:path';
import type {
  PageComparison,
  PageTestResultWithMetrics,
  PerformanceComparisonData,
  PerformanceDifference,
} from './types.js';

function loadPerformanceData(): {
  preData: PageTestResultWithMetrics[];
  withData: PageTestResultWithMetrics[];
  preErrorBoundariesFile: string;
  withErrorBoundariesFile: string;
} {
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');

  if (!fs.existsSync(resultsDir)) {
    console.error('❌ Results directory not found. Please run performance tests first.');
    process.exit(1);
  }

  const files = fs.readdirSync(resultsDir);

  const preErrorBoundariesFile = files.find(
    (f) => f.includes('pre-error-boundaries') && f.endsWith('.json')
  );
  const withErrorBoundariesFile = files.find(
    (f) => f.includes('with-error-boundaries') && f.endsWith('.json')
  );

  if (!preErrorBoundariesFile || !withErrorBoundariesFile) {
    console.error('❌ Could not find both performance result files');
    console.log(
      'Available files:',
      files.filter((f) => f.endsWith('.json'))
    );
    console.log('\nPlease ensure you have run performance tests for both versions:');
    console.log('1. npm run perf:test pre-error-boundaries');
    console.log('2. npm run perf:test with-error-boundaries');
    process.exit(1);
  }

  console.log(`📁 Loading: ${preErrorBoundariesFile}`);
  console.log(`📁 Loading: ${withErrorBoundariesFile}`);

  const preData: PageTestResultWithMetrics[] = JSON.parse(
    fs.readFileSync(path.join(resultsDir, preErrorBoundariesFile), 'utf8')
  );
  const withData: PageTestResultWithMetrics[] = JSON.parse(
    fs.readFileSync(path.join(resultsDir, withErrorBoundariesFile), 'utf8')
  );

  return { preData, withData, preErrorBoundariesFile, withErrorBoundariesFile };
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

export function generateComparison(): void {
  const { preData, withData, preErrorBoundariesFile, withErrorBoundariesFile } =
    loadPerformanceData();

  console.log('\n🔍 PERFORMANCE COMPARISON ANALYSIS');
  console.log('='.repeat(60));
  console.log(`📋 Pre-Error-Boundaries: ${preErrorBoundariesFile}`);
  console.log(`📋 With-Error-Boundaries: ${withErrorBoundariesFile}`);
  console.log('='.repeat(60));

  const comparison: PageComparison[] = [];
  let totalPreTime = 0;
  let totalWithTime = 0;

  console.log('\n📊 PAGE-BY-PAGE COMPARISON:');
  console.log('-'.repeat(80));
  console.log(
    'Page'.padEnd(25) + 'Before'.padEnd(12) + 'After'.padEnd(12) + 'Difference'.padEnd(20)
  );
  console.log('-'.repeat(80));

  preData.forEach((prePage) => {
    const withPage = withData.find((p) => p.url === prePage.url);
    if (withPage && !prePage.error && !withPage.error) {
      const diff = calculateDifference(prePage.totalLoadTime, withPage.totalLoadTime);

      const pageName = prePage.url.replace('http://localhost:3000', '') || '/';
      console.log(
        pageName.padEnd(25) +
          `${prePage.totalLoadTime}ms`.padEnd(12) +
          `${withPage.totalLoadTime}ms`.padEnd(12) +
          diff.formatted.padEnd(20)
      );

      comparison.push({
        page: pageName,
        before: prePage.totalLoadTime,
        after: withPage.totalLoadTime,
        difference: diff,
      });

      totalPreTime += prePage.totalLoadTime;
      totalWithTime += withPage.totalLoadTime;
    }
  });

  if (comparison.length === 0) {
    console.log('❌ No matching pages found for comparison');
    return;
  }

  console.log('-'.repeat(80));
  const totalDiff = calculateDifference(totalPreTime, totalWithTime);
  console.log(
    'TOTAL'.padEnd(25) +
      `${totalPreTime}ms`.padEnd(12) +
      `${totalWithTime}ms`.padEnd(12) +
      totalDiff.formatted.padEnd(20)
  );

  const avgBefore = Math.round(totalPreTime / comparison.length);
  const avgAfter = Math.round(totalWithTime / comparison.length);
  const avgDiff = calculateDifference(avgBefore, avgAfter);

  console.log(
    'AVERAGE'.padEnd(25) +
      `${avgBefore}ms`.padEnd(12) +
      `${avgAfter}ms`.padEnd(12) +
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
      totalBefore: totalPreTime,
      totalAfter: totalWithTime,
      totalDifference: totalDiff,
      averageBefore: avgBefore,
      averageAfter: avgAfter,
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
  const comparisonFile = `performance-comparison-${timestamp}.json`;
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
  const filepath = path.join(resultsDir, comparisonFile);

  fs.writeFileSync(filepath, JSON.stringify(comparisonData, null, 2));

  console.log(`\n📝 Detailed comparison saved to: ${filepath}`);
}
