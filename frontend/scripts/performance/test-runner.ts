import { execSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import puppeteer, { type Browser, type Page } from 'puppeteer';
import type { PageTestResultWithMetrics, PerformanceMetrics } from './types.js';

const TEST_PAGES = [
  '/',
  '/analytics',
  '/data-library',
  '/equipment',
  '/projects',
  '/reports',
  '/team',
  '/upload',
] as const;

function getVersionInfo(): {
  branch: string;
  commit: string;
  layoutChecksum: string;
  errorBoundaryExists: boolean;
} {
  const branch = execSync('git branch --show-current', { encoding: 'utf8' }).trim();
  const commit = execSync('git rev-parse HEAD', { encoding: 'utf8' }).trim().substring(0, 8);

  // Check if layout.tsx contains error boundary
  const layoutPath = path.join(process.cwd(), 'src', 'app', 'layout.tsx');
  const layoutContent = fs.readFileSync(layoutPath, 'utf8');
  const errorBoundaryExists = layoutContent.includes('FeatureErrorBoundary');

  // Simple checksum of layout file to detect changes
  const crypto = require('node:crypto');
  const layoutChecksum = crypto
    .createHash('md5')
    .update(layoutContent)
    .digest('hex')
    .substring(0, 8);

  return {
    branch,
    commit,
    layoutChecksum,
    errorBoundaryExists,
  };
}

async function measurePageLoadTime(page: Page, url: string): Promise<PageTestResultWithMetrics> {
  const startTime = Date.now();

  // Start measuring performance
  await page.goto(url, {
    waitUntil: 'networkidle2',
    timeout: 30000,
  });

  const endTime = Date.now();
  const loadTime = endTime - startTime;

  // Get additional performance metrics
  const performanceMetrics = await page.evaluate((): PerformanceMetrics => {
    const navigation = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    return {
      domContentLoaded: navigation.domContentLoadedEventEnd - navigation.domContentLoadedEventStart,
      loadComplete: navigation.loadEventEnd - navigation.loadEventStart,
      firstPaint: performance.getEntriesByName('first-paint')[0]?.startTime || 0,
      firstContentfulPaint:
        performance.getEntriesByName('first-contentful-paint')[0]?.startTime || 0,
    };
  });

  return {
    url,
    totalLoadTime: loadTime,
    ...performanceMetrics,
  };
}

export async function runPerformanceTest(
  version: string
): Promise<{ results: PageTestResultWithMetrics[]; filename: string }> {
  // Get version information for verification
  const versionInfo = getVersionInfo();

  console.log(`\n🔍 VERSION VERIFICATION:`);
  console.log(`📋 Testing version: ${version}`);
  console.log(`🌿 Git branch: ${versionInfo.branch}`);
  console.log(`📝 Git commit: ${versionInfo.commit}`);
  console.log(`🔒 Layout checksum: ${versionInfo.layoutChecksum}`);
  console.log(
    `🛡️  Error boundaries: ${versionInfo.errorBoundaryExists ? '✅ PRESENT' : '❌ NOT PRESENT'}`
  );
  console.log('='.repeat(60));

  const browser: Browser = await puppeteer.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox'],
  });

  const page: Page = await browser.newPage();
  await page.setViewport({ width: 1920, height: 1080 });

  const baseUrl = 'http://localhost:3100';
  const results: PageTestResultWithMetrics[] = [];

  console.log(`\n🚀 Starting performance test for ${version} version...\n`);

  for (const pagePath of TEST_PAGES) {
    const url = `${baseUrl}${pagePath}`;
    console.log(`📊 Testing ${url}...`);

    try {
      // Run the test 3 times and take the average
      const measurements: PageTestResultWithMetrics[] = [];
      for (let i = 0; i < 3; i++) {
        const result = await measurePageLoadTime(page, url);
        measurements.push(result);
        await new Promise((resolve) => setTimeout(resolve, 1000)); // Wait between measurements
      }

      // Calculate averages
      const avgResult: PageTestResultWithMetrics = {
        url,
        totalLoadTime: Math.round(measurements.reduce((sum, m) => sum + m.totalLoadTime, 0) / 3),
        domContentLoaded: Math.round(
          measurements.reduce((sum, m) => sum + m.domContentLoaded, 0) / 3
        ),
        loadComplete: Math.round(measurements.reduce((sum, m) => sum + m.loadComplete, 0) / 3),
        firstPaint: Math.round(measurements.reduce((sum, m) => sum + m.firstPaint, 0) / 3),
        firstContentfulPaint: Math.round(
          measurements.reduce((sum, m) => sum + m.firstContentfulPaint, 0) / 3
        ),
      };

      results.push(avgResult);
      console.log(`   ✅ ${pagePath}: ${avgResult.totalLoadTime}ms`);
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : 'Unknown error';
      console.log(`   ❌ ${pagePath}: Failed - ${errorMessage}`);
      results.push({
        url,
        error: errorMessage,
        totalLoadTime: 0,
        domContentLoaded: 0,
        loadComplete: 0,
        firstPaint: 0,
        firstContentfulPaint: 0,
      });
    }
  }

  await browser.close();

  // Save results to file
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  const sanitizedVersion = version.replace(/[/\\:*?"<>|]/g, '-');
  const filename = `performance-${sanitizedVersion}-${timestamp}.json`;
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');

  // Ensure results directory exists
  if (!fs.existsSync(resultsDir)) {
    fs.mkdirSync(resultsDir, { recursive: true });
  }

  const filepath = path.join(resultsDir, filename);
  const resultData = {
    version: versionInfo,
    timestamp: new Date().toISOString(),
    results,
  };
  fs.writeFileSync(filepath, JSON.stringify(resultData, null, 2));

  console.log(`\n📝 Results saved to ${filepath}`);
  console.log(`\n📊 Performance Summary for ${version}:`);
  console.log('='.repeat(50));

  results.forEach((result) => {
    if (result.error) {
      console.log(`${result.url.padEnd(25)} FAILED: ${result.error}`);
    } else {
      console.log(`${result.url.padEnd(25)} ${result.totalLoadTime}ms`);
    }
  });

  return { results, filename: filepath };
}
