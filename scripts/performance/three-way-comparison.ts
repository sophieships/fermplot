#!/usr/bin/env tsx

import { execSync, spawn, ChildProcess } from 'child_process';
import fs from 'fs';
import path from 'path';
import puppeteer from 'puppeteer';

interface TestResult {
  url: string;
  totalLoadTime: number;
  domContentLoaded: number;
  loadComplete: number;
  firstPaint: number;
  firstContentfulPaint: number;
  error?: string;
}

function log(message: string): void {
  console.log(`🔍 ${message}`);
}

function error(message: string): void {
  console.error(`❌ ${message}`);
}

function success(message: string): void {
  console.log(`✅ ${message}`);
}

function getCurrentBranch(): string {
  try {
    return execSync('git branch --show-current', { encoding: 'utf8' }).trim();
  } catch {
    error('Failed to get current branch');
    process.exit(1);
  }
}

function getLatestCommit(branch?: string): string {
  try {
    const cmd = branch ? `git rev-parse ${branch}` : 'git rev-parse HEAD';
    return execSync(cmd, { encoding: 'utf8' }).trim().substring(0, 8);
  } catch {
    error(`Failed to get commit for ${branch || 'current branch'}`);
    process.exit(1);
  }
}

function checkForUncommittedChanges(): void {
  try {
    const status = execSync('git status --porcelain', { encoding: 'utf8' });
    if (status.trim()) {
      error('You have uncommitted changes. Please commit or stash them before running performance comparison.');
      console.log('\nUncommitted changes:');
      console.log(status);
      process.exit(1);
    }
  } catch {
    error('Failed to check git status');
    process.exit(1);
  }
}

function checkDevServerRunning(): boolean {
  try {
    execSync('curl -s http://localhost:3000 > /dev/null', { encoding: 'utf8' });
    return true;
  } catch {
    return false;
  }
}

function killDevServer(): void {
  try {
    execSync('pkill -f "next dev" || true', { stdio: 'inherit' });
    execSync('sleep 2');
  } catch {
    // Ignore errors - the process might not be running
  }
}

function startDevServer(): Promise<ChildProcess> {
  return new Promise((resolve, reject) => {
    log('Starting development server...');
    const server = spawn('npm', ['run', 'dev'], { 
      stdio: 'pipe',
      detached: true
    });
    
    let output = '';
    
    const handleData = (data: Buffer) => {
      output += data.toString();
      if (output.includes('Ready in')) {
        resolve(server);
      }
    };

    server.stdout?.on('data', handleData);
    server.stderr?.on('data', handleData);
    
    setTimeout(() => {
      reject(new Error('Dev server startup timeout'));
    }, 60000);
  });
}

function waitForServer(): Promise<void> {
  return new Promise((resolve) => {
    const checkServer = (): void => {
      if (checkDevServerRunning()) {
        resolve();
      } else {
        setTimeout(checkServer, 1000);
      }
    };
    checkServer();
  });
}

async function runPerformanceTestLegacy(versionName: string): Promise<void> {
  log(`Running legacy performance test for ${versionName}...`);
  
  try {
    // For the baseline commit, we need to use a simple performance test
    // since it doesn't have the full test runner
    await runSimplePuppeteerTest(versionName);
    success(`Performance test completed for ${versionName}`);
  } catch (err) {
    error(`Performance test failed for ${versionName}`);
    throw err;
  }
}

async function runPerformanceTest(versionName: string): Promise<void> {
  log(`Running performance test for ${versionName}...`);
  
  try {
    execSync(`npm run perf:test "${versionName}"`, { stdio: 'inherit' });
    success(`Performance test completed for ${versionName}`);
  } catch (err) {
    error(`Performance test failed for ${versionName}`);
    throw err;
  }
}

async function runSimplePuppeteerTest(versionName: string): Promise<void> {
  const TEST_PAGES = [
    '/',
    '/analytics',
    '/data-library',
    '/equipment',
    '/projects',
    '/reports',
    '/team',
    '/upload'
  ];

  const browser = await puppeteer.launch({ 
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox']
  });
  
  const page = await browser.newPage();
  await page.setViewport({ width: 1920, height: 1080 });
  
  const baseUrl = 'http://localhost:3000';
  const results: TestResult[] = [];
  
  log(`Testing ${versionName} (simple test)...`);
  
  for (const pagePath of TEST_PAGES) {
    const url = `${baseUrl}${pagePath}`;
    log(`📊 Testing ${url}...`);
    
    try {
      // Run the test 3 times and take the average
      const measurements: number[] = [];
      for (let i = 0; i < 3; i++) {
        const startTime = Date.now();
        await page.goto(url, { 
          waitUntil: 'networkidle2',
          timeout: 30000 
        });
        const endTime = Date.now();
        measurements.push(endTime - startTime);
        await new Promise(resolve => setTimeout(resolve, 1000));
      }
      
      const avgLoadTime = Math.round(measurements.reduce((sum, m) => sum + m, 0) / 3);
      
      results.push({
        url,
        totalLoadTime: avgLoadTime,
        domContentLoaded: 0,
        loadComplete: 0,
        firstPaint: 0,
        firstContentfulPaint: 0,
      });
      
      log(`   ✅ ${pagePath}: ${avgLoadTime}ms`);
      
    } catch (err) {
      log(`   ❌ ${pagePath}: Failed`);
      results.push({
        url,
        error: `${err}`,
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
  const sanitizedVersion = versionName.replace(/[\/\\:*?"<>|]/g, '-');
  const filename = `performance-${sanitizedVersion}-${timestamp}.json`;
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
  
  if (!fs.existsSync(resultsDir)) {
    fs.mkdirSync(resultsDir, { recursive: true });
  }
  
  const filepath = path.join(resultsDir, filename);
  fs.writeFileSync(filepath, JSON.stringify(results, null, 2));
  
  log(`📝 Results saved to ${filepath}`);
}

async function main(): Promise<void> {
  const currentBranch = getCurrentBranch();
  const currentCommit = getLatestCommit();
  
  log('🔬 THREE-WAY PERFORMANCE COMPARISON');
  log('='.repeat(70));
  log('Comparing:');
  log('  1. BASELINE: d8211ff (before performance testing infrastructure)'); 
  log('  2. MAIN: 24192bc (with performance testing, no error boundaries)');
  log('  3. CURRENT: feat/error-boundaries (with performance testing + error boundaries)');
  log('='.repeat(70));
  
  if (currentBranch === 'main') {
    error('Please switch to the feat/error-boundaries branch first.');
    process.exit(1);
  }
  
  checkForUncommittedChanges();
  
  try {
    killDevServer();
    
    // Test 1: Baseline commit (d8211ff)
    log('\n1️⃣ Testing BASELINE (d8211ff - pure baseline, no perf testing)');
    log('='.repeat(50));
    
    execSync('git checkout d8211ff', { stdio: 'inherit' });
    log('Installing dependencies for baseline...');
    execSync('npm install', { stdio: 'inherit' });
    
    const baselineServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTestLegacy('baseline-d8211ff');
    
    if (baselineServer.pid) {
      process.kill(-baselineServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Test 2: Main branch (24192bc)
    log('\n2️⃣ Testing MAIN BRANCH (24192bc - with perf testing, no error boundaries)');
    log('='.repeat(50));
    
    execSync('git checkout 24192bc', { stdio: 'inherit' });
    log('Installing dependencies for main...');
    execSync('npm install', { stdio: 'inherit' });
    
    const mainServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTest('main-24192bc');
    
    if (mainServer.pid) {
      process.kill(-mainServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Test 3: Current error-boundaries branch
    log('\n3️⃣ Testing ERROR-BOUNDARIES BRANCH (current - with perf testing + error boundaries)');
    log('='.repeat(50));
    
    execSync(`git checkout ${currentBranch}`, { stdio: 'inherit' });
    log('Installing dependencies for error-boundaries...');
    execSync('npm install', { stdio: 'inherit' });
    
    const errorBoundariesServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTest(`error-boundaries-${currentCommit}`);
    
    if (errorBoundariesServer.pid) {
      process.kill(-errorBoundariesServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Generate three-way comparison
    log('\n4️⃣ Generating three-way comparison analysis...');
    log('='.repeat(50));
    
    await generateThreeWayAnalysis();
    
    success('\n🎉 Three-way performance comparison complete!');
    log(`\n📊 COMPARISON SUMMARY:`);
    log(`   ✅ Baseline tested: d8211ff (pure baseline)`);
    log(`   ✅ Main tested: 24192bc (+ performance testing infrastructure)`);
    log(`   ✅ Current tested: ${currentBranch} ${currentCommit} (+ error boundaries)`);
    log(`\nResults available in: scripts/performance/results/`);
    log(`Check the three-way-comparison analysis file for detailed insights.`);
    
  } catch (err) {
    const errorMessage = err instanceof Error ? err.message : 'Unknown error';
    error(`Three-way comparison failed: ${errorMessage}`);
    
    // Ensure we're back on the original branch
    try {
      execSync(`git checkout ${currentBranch}`, { stdio: 'inherit' });
    } catch {
      error(`Failed to switch back to ${currentBranch}`);
    }
    
    process.exit(1);
  }
}

async function generateThreeWayAnalysis(): Promise<void> {
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
  const files = fs.readdirSync(resultsDir).filter(f => f.endsWith('.json') && !f.includes('comparison'));
  
  // Find the latest test results for each version
  const baselineFile = files
    .filter(f => f.includes('baseline-d8211ff'))
    .sort()
    .pop();
    
  const mainFile = files
    .filter(f => f.includes('main-24192bc'))
    .sort()
    .pop();
    
  const errorBoundariesFile = files
    .filter(f => f.includes('error-boundaries'))
    .sort()
    .pop();
  
  if (!baselineFile || !mainFile || !errorBoundariesFile) {
    error('Could not find all three test result files');
    return;
  }
  
  log(`📁 Baseline: ${baselineFile}`);
  log(`📁 Main: ${mainFile}`);
  log(`📁 Error-boundaries: ${errorBoundariesFile}`);
  
  const baselineData = JSON.parse(fs.readFileSync(path.join(resultsDir, baselineFile), 'utf8'));
  const mainData = JSON.parse(fs.readFileSync(path.join(resultsDir, mainFile), 'utf8'));
  const errorBoundariesData = JSON.parse(fs.readFileSync(path.join(resultsDir, errorBoundariesFile), 'utf8'));
  
  // Handle different formats
  const baseline = Array.isArray(baselineData) ? baselineData : baselineData.results;
  const main = Array.isArray(mainData) ? mainData : mainData.results;
  const errorBoundaries = Array.isArray(errorBoundariesData) ? errorBoundariesData : errorBoundariesData.results;
  
  console.log('\n🔬 THREE-WAY PERFORMANCE ANALYSIS');
  console.log('='.repeat(80));
  console.log('Page'.padEnd(20) + 'Baseline'.padEnd(12) + 'Main'.padEnd(12) + 'Error-Boundaries'.padEnd(18) + 'Main vs Base'.padEnd(15) + 'EB vs Main'.padEnd(15));
  console.log('='.repeat(80));
  
  let totalBaseline = 0;
  let totalMain = 0;
  let totalErrorBoundaries = 0;
  let pageCount = 0;
  
  baseline.forEach((baselinePage: TestResult) => {
    const mainPage = main.find((p: TestResult) => p.url === baselinePage.url);
    const errorBoundariesPage = errorBoundaries.find((p: TestResult) => p.url === baselinePage.url);
    
    if (mainPage && errorBoundariesPage && !baselinePage.error && !mainPage.error && !errorBoundariesPage.error) {
      const pageName = baselinePage.url.replace('http://localhost:3000', '') || '/';
      
      const mainVsBaseDiff = mainPage.totalLoadTime - baselinePage.totalLoadTime;
      const mainVsBasePercent = ((mainVsBaseDiff / baselinePage.totalLoadTime) * 100).toFixed(1);
      const mainVsBaseFormatted = `${mainVsBaseDiff >= 0 ? '+' : ''}${mainVsBaseDiff}ms (${mainVsBasePercent}%)`;
      
      const ebVsMainDiff = errorBoundariesPage.totalLoadTime - mainPage.totalLoadTime;
      const ebVsMainPercent = ((ebVsMainDiff / mainPage.totalLoadTime) * 100).toFixed(1);
      const ebVsMainFormatted = `${ebVsMainDiff >= 0 ? '+' : ''}${ebVsMainDiff}ms (${ebVsMainPercent}%)`;
      
      console.log(
        pageName.padEnd(20) + 
        `${baselinePage.totalLoadTime}ms`.padEnd(12) + 
        `${mainPage.totalLoadTime}ms`.padEnd(12) + 
        `${errorBoundariesPage.totalLoadTime}ms`.padEnd(18) +
        mainVsBaseFormatted.padEnd(15) +
        ebVsMainFormatted.padEnd(15)
      );
      
      totalBaseline += baselinePage.totalLoadTime;
      totalMain += mainPage.totalLoadTime;
      totalErrorBoundaries += errorBoundariesPage.totalLoadTime;
      pageCount++;
    }
  });
  
  console.log('='.repeat(80));
  
  const totalMainVsBaseDiff = totalMain - totalBaseline;
  const totalMainVsBasePercent = ((totalMainVsBaseDiff / totalBaseline) * 100).toFixed(1);
  const totalMainVsBaseFormatted = `${totalMainVsBaseDiff >= 0 ? '+' : ''}${totalMainVsBaseDiff}ms (${totalMainVsBasePercent}%)`;
  
  const totalEbVsMainDiff = totalErrorBoundaries - totalMain;
  const totalEbVsMainPercent = ((totalEbVsMainDiff / totalMain) * 100).toFixed(1);
  const totalEbVsMainFormatted = `${totalEbVsMainDiff >= 0 ? '+' : ''}${totalEbVsMainDiff}ms (${totalEbVsMainPercent}%)`;
  
  console.log(
    'TOTAL'.padEnd(20) + 
    `${totalBaseline}ms`.padEnd(12) + 
    `${totalMain}ms`.padEnd(12) + 
    `${totalErrorBoundaries}ms`.padEnd(18) +
    totalMainVsBaseFormatted.padEnd(15) +
    totalEbVsMainFormatted.padEnd(15)
  );
  
  console.log('\n🎯 KEY INSIGHTS:');
  console.log('='.repeat(50));
  console.log(`📊 Performance Testing Infrastructure Impact:`);
  console.log(`   Baseline → Main: ${totalMainVsBaseFormatted}`);
  console.log(`📊 Error Boundaries Impact:`);
  console.log(`   Main → Error-Boundaries: ${totalEbVsMainFormatted}`);
  
  const overallChange = totalErrorBoundaries - totalBaseline;
  const overallPercent = ((overallChange / totalBaseline) * 100).toFixed(1);
  console.log(`📊 Overall Impact (Baseline → Error-Boundaries):`);
  console.log(`   ${overallChange >= 0 ? '+' : ''}${overallChange}ms (${overallPercent}%)`);
  
  // Save detailed analysis
  const analysis = {
    baseline: { total: totalBaseline, average: Math.round(totalBaseline / pageCount) },
    main: { total: totalMain, average: Math.round(totalMain / pageCount) },
    errorBoundaries: { total: totalErrorBoundaries, average: Math.round(totalErrorBoundaries / pageCount) },
    performanceTestingImpact: {
      absolute: totalMainVsBaseDiff,
      percent: totalMainVsBasePercent,
      formatted: totalMainVsBaseFormatted
    },
    errorBoundariesImpact: {
      absolute: totalEbVsMainDiff,
      percent: totalEbVsMainPercent,
      formatted: totalEbVsMainFormatted
    },
    overallImpact: {
      absolute: overallChange,
      percent: overallPercent,
      formatted: `${overallChange >= 0 ? '+' : ''}${overallChange}ms (${overallPercent}%)`
    }
  };
  
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  const analysisFile = `three-way-comparison-${timestamp}.json`;
  const filepath = path.join(resultsDir, analysisFile);
  
  fs.writeFileSync(filepath, JSON.stringify(analysis, null, 2));
  log(`📝 Three-way analysis saved to: ${filepath}`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch(console.error);
} 