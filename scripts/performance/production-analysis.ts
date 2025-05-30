#!/usr/bin/env tsx

import { execSync, spawn, ChildProcess } from 'child_process';
import fs from 'fs';
import path from 'path';
import puppeteer from 'puppeteer';

interface ProductionMetrics {
  bundleAnalysis: {
    totalJS: number;
    sharedJS: number;
    pageSpecificJS: number;
    route: string;
  }[];
  coreWebVitals: {
    route: string;
    fcp: number; // First Contentful Paint
    lcp: number; // Largest Contentful Paint
    cls: number; // Cumulative Layout Shift
    fid: number; // First Input Delay
    ttfb: number; // Time to First Byte
  }[];
  networkAnalysis: {
    route: string;
    totalRequests: number;
    totalSize: number;
    jsSize: number;
    cssSize: number;
    imageSize: number;
    cacheableResources: number;
  }[];
}

function log(message: string): void {
  console.log(`📊 ${message}`);
}

function analyzeBuildOutput(): ProductionMetrics['bundleAnalysis'] {
  log('Analyzing production bundle sizes...');
  
  const buildDir = path.join(process.cwd(), '.next');
  const buildManifest = path.join(buildDir, 'build-manifest.json');
  
  if (!fs.existsSync(buildManifest)) {
    throw new Error('Build manifest not found. Please run "npm run build" first.');
  }
  
  const manifest = JSON.parse(fs.readFileSync(buildManifest, 'utf8'));
  const routes = [
    '/',
    '/analytics', 
    '/data-library',
    '/equipment',
    '/projects',
    '/reports',
    '/team',
    '/upload'
  ];
  
  const results: ProductionMetrics['bundleAnalysis'] = [];
  
  // Get shared chunk sizes
  const sharedChunks = manifest.pages['/'] || [];
  const sharedSize = sharedChunks.reduce((total: number, chunk: string) => {
    const chunkPath = path.join(buildDir, 'static', chunk);
    try {
      const stats = fs.statSync(chunkPath);
      return total + Math.round(stats.size / 1024); // Convert to KB
    } catch {
      return total;
    }
  }, 0);
  
  routes.forEach(route => {
    const pageChunks = manifest.pages[route] || [];
    const pageSpecificSize = pageChunks.reduce((total: number, chunk: string) => {
      // Skip shared chunks
      if (sharedChunks.includes(chunk)) return total;
      
      const chunkPath = path.join(buildDir, 'static', chunk);
      try {
        const stats = fs.statSync(chunkPath);
        return total + Math.round(stats.size / 1024); // Convert to KB
      } catch {
        return total;
      }
    }, 0);
    
    results.push({
      route,
      pageSpecificJS: pageSpecificSize,
      sharedJS: sharedSize,
      totalJS: pageSpecificSize + sharedSize
    });
  });
  
  return results;
}

function startProductionServer(): Promise<ChildProcess> {
  return new Promise((resolve, reject) => {
    log('Starting production server...');
    const server = spawn('npm', ['run', 'start'], { 
      stdio: 'pipe',
      detached: true
    });
    
    server.on('error', (error) => {
      reject(new Error(`Failed to start production server: ${error.message}`));
    });
    
    // Give the server a moment to start, then we'll check if it's accessible
    setTimeout(() => {
      resolve(server);
    }, 2000);
  });
}

function waitForServer(maxAttempts = 15): Promise<void> {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    
    const checkServer = (): void => {
      attempts++;
      try {
        execSync('curl -s http://localhost:3000 > /dev/null 2>&1');
        log('Production server is ready!');
        resolve();
      } catch {
        if (attempts >= maxAttempts) {
          reject(new Error(`Server not accessible after ${maxAttempts} attempts`));
          return;
        }
        log(`Waiting for server... (${attempts}/${maxAttempts})`);
        setTimeout(checkServer, 1000);
      }
    };
    checkServer();
  });
}

async function measureCoreWebVitals(): Promise<ProductionMetrics['coreWebVitals']> {
  log('Measuring Core Web Vitals in production mode...');
  
  const routes = [
    '/',
    '/analytics',
    '/data-library',
    '/equipment',
    '/projects',
    '/reports',
    '/team',
    '/upload'
  ];

  // Start production server and wait for it to be ready
  const server = await startProductionServer();
  await waitForServer();
  
  const browser = await puppeteer.launch({ 
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox']
  });
  
  const results: ProductionMetrics['coreWebVitals'] = [];
  
  for (const route of routes) {
    const page = await browser.newPage();
    
    try {
      log(`Measuring ${route}...`);
      
      // Enable performance metrics
      await page.setCacheEnabled(false);
      
      const url = `http://localhost:3000${route}`;
      
      // Navigate and wait for network idle
      await page.goto(url, { waitUntil: 'networkidle0' });
      
      // Get Core Web Vitals
      const vitals = await page.evaluate(() => {
        return new Promise<{
          fcp: number;
          lcp: number;
          cls: number;
          fid: number;
          ttfb: number;
        }>((resolve) => {
          // Get paint timings
          const paintEntries = performance.getEntriesByType('paint');
          const fcp = paintEntries.find(entry => entry.name === 'first-contentful-paint')?.startTime || 0;
          
          // Get navigation timing
          const navigation = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
          const ttfb = navigation.responseStart - navigation.fetchStart;
          
          // For LCP, we'll use a simple approximation
          const lcp = navigation.loadEventEnd - navigation.fetchStart;
          
          resolve({
            fcp,
            lcp,
            cls: 0, // Would need observer for real CLS
            fid: 0, // Would need real user interaction
            ttfb
          });
        });
      });
      
      results.push({
        route,
        fcp: Number(vitals.fcp.toFixed(0)),
        lcp: Number(vitals.lcp.toFixed(0)),
        cls: vitals.cls,
        fid: vitals.fid,
        ttfb: Number(vitals.ttfb.toFixed(0))
      });
      
    } catch (err) {
      log(`Failed to measure ${route}: ${err}`);
    } finally {
      await page.close();
    }
  }
  
  await browser.close();
  
  // Kill the server
  try {
    process.kill(server.pid!);
  } catch {
    // Fallback to pkill
    try {
      execSync('pkill -f "next start"');
    } catch {
      // Ignore errors
    }
  }
  
  return results;
}

async function analyzeNetworkRequests(): Promise<ProductionMetrics['networkAnalysis']> {
  log('Analyzing network requests and resource sizes...');
  
  const routes = [
    '/',
    '/analytics',
    '/data-library',
    '/equipment',
    '/projects',
    '/reports',
    '/team',
    '/upload'
  ];

  // Start production server and wait for it to be ready
  const server = await startProductionServer();
  await waitForServer();
  
  const browser = await puppeteer.launch({ 
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox']
  });
  
  const results: ProductionMetrics['networkAnalysis'] = [];
  
  for (const route of routes) {
    const page = await browser.newPage();
    
    try {
      const requests: Array<{
        url: string;
        status: number;
        size: string | number;
        type: string;
        fromCache: boolean;
      }> = [];
      
      page.on('response', (response) => {
        requests.push({
          url: response.url(),
          status: response.status(),
          size: response.headers()['content-length'] || 0,
          type: response.request().resourceType(),
          fromCache: response.fromCache()
        });
      });
      
      const url = `http://localhost:3000${route}`;
      await page.goto(url, { waitUntil: 'networkidle0' });
      
      // Analyze requests
      const totalRequests = requests.length;
      const totalSize = requests.reduce((sum, req) => sum + parseInt(String(req.size || '0')), 0);
      const jsSize = requests
        .filter(req => req.type === 'script')
        .reduce((sum, req) => sum + parseInt(String(req.size || '0')), 0);
      const cssSize = requests
        .filter(req => req.type === 'stylesheet')
        .reduce((sum, req) => sum + parseInt(String(req.size || '0')), 0);
      const imageSize = requests
        .filter(req => req.type === 'image')
        .reduce((sum, req) => sum + parseInt(String(req.size || '0')), 0);
      const cacheableResources = requests.filter(req => req.fromCache).length;
      
      results.push({
        route,
        totalRequests,
        totalSize,
        jsSize,
        cssSize,
        imageSize,
        cacheableResources
      });
      
    } catch (err) {
      log(`Failed to analyze ${route}: ${err}`);
    } finally {
      await page.close();
    }
  }
  
  await browser.close();
  
  // Kill the server
  try {
    process.kill(server.pid!);
  } catch {
    // Fallback to pkill
    try {
      execSync('pkill -f "next start"');
    } catch {
      // Ignore errors
    }
  }
  
  return results;
}

function generateProductionAnalysisReport(metrics: ProductionMetrics): void {
  console.log('\n🏭 PRODUCTION PERFORMANCE ANALYSIS');
  console.log('='.repeat(80));
  
  console.log('\n📦 BUNDLE SIZE ANALYSIS (What Users Download):');
  console.log('-'.repeat(60));
  console.log('Route'.padEnd(20) + 'Page JS'.padEnd(15) + 'Total JS'.padEnd(15) + 'Size Rating');
  console.log('-'.repeat(60));
  
  metrics.bundleAnalysis.forEach(route => {
    const sizeRating = route.totalJS < 300 ? '🟢 Good' : 
                      route.totalJS < 500 ? '🟡 Fair' : '🔴 Poor';
    
    console.log(
      route.route.padEnd(20) +
      `${route.pageSpecificJS}kB`.padEnd(15) +
      `${route.totalJS}kB`.padEnd(15) +
      sizeRating
    );
  });
  
  console.log('\n⚡ CORE WEB VITALS (User Experience Metrics):');
  console.log('-'.repeat(70));
  console.log('Route'.padEnd(20) + 'FCP'.padEnd(10) + 'LCP'.padEnd(10) + 'TTFB'.padEnd(10) + 'Rating');
  console.log('-'.repeat(70));
  
  metrics.coreWebVitals.forEach(route => {
    const lcpRating = route.lcp < 2500 ? '🟢 Good' : 
                     route.lcp < 4000 ? '🟡 Fair' : '🔴 Poor';
    const fcpRating = route.fcp < 1800 ? '🟢 Good' : 
                     route.fcp < 3000 ? '🟡 Fair' : '🔴 Poor';
    
    console.log(
      route.route.padEnd(20) +
      `${route.fcp}ms`.padEnd(10) +
      `${route.lcp}ms`.padEnd(10) +
      `${route.ttfb}ms`.padEnd(10) +
      `${fcpRating} / ${lcpRating}`
    );
  });
  
  console.log('\n🌐 NETWORK EFFICIENCY:');
  console.log('-'.repeat(70));
  console.log('Route'.padEnd(20) + 'Requests'.padEnd(12) + 'Total Size'.padEnd(15) + 'JS Size'.padEnd(12) + 'Cached');
  console.log('-'.repeat(70));
  
  metrics.networkAnalysis.forEach(route => {
    const totalSizeKB = (route.totalSize / 1024).toFixed(1);
    const jsSizeKB = (route.jsSize / 1024).toFixed(1);
    const cacheRatio = ((route.cacheableResources / route.totalRequests) * 100).toFixed(0);
    
    console.log(
      route.route.padEnd(20) +
      route.totalRequests.toString().padEnd(12) +
      `${totalSizeKB}kB`.padEnd(15) +
      `${jsSizeKB}kB`.padEnd(12) +
      `${cacheRatio}%`
    );
  });
  
  console.log('\n🎯 REAL-WORLD PERFORMANCE INSIGHTS:');
  console.log('='.repeat(50));
  
  // Calculate averages
  const avgLCP = metrics.coreWebVitals.reduce((sum, m) => sum + m.lcp, 0) / metrics.coreWebVitals.length;
  const avgFCP = metrics.coreWebVitals.reduce((sum, m) => sum + m.fcp, 0) / metrics.coreWebVitals.length;
  const avgBundleSize = metrics.bundleAnalysis.reduce((sum, m) => sum + m.totalJS, 0) / metrics.bundleAnalysis.length;
  
  console.log(`📊 Average First Contentful Paint: ${avgFCP.toFixed(0)}ms`);
  console.log(`📊 Average Largest Contentful Paint: ${avgLCP.toFixed(0)}ms`);
  console.log(`📊 Average Bundle Size: ${avgBundleSize.toFixed(1)}kB`);
  
  // Performance recommendations
  console.log('\n💡 PERFORMANCE RECOMMENDATIONS:');
  if (avgLCP > 2500) {
    console.log('🔴 LCP is slow - Consider code splitting and lazy loading');
  }
  if (avgBundleSize > 400) {
    console.log('🟡 Bundle size is large - Consider tree shaking and dynamic imports');
  }
  if (avgFCP < 1800) {
    console.log('🟢 FCP is good - Users see content quickly');
  }
  
  console.log('\n📈 CORRELATION TO USER EXPERIENCE:');
  console.log('• Bundle Size → Download time on slower networks');
  console.log('• FCP → Time until user sees something');
  console.log('• LCP → Time until page feels "ready"');
  console.log('• TTFB → Server response performance');
  console.log('• Network requests → Total load complexity');
}

async function main(): Promise<void> {
  console.log('🏭 PRODUCTION PERFORMANCE ANALYSIS');
  console.log('='.repeat(50));
  console.log('This analysis shows metrics that correlate to real user experience');
  console.log('');
  
  try {
    // Build the app first
    log('Building production version...');
    execSync('npm run build', { stdio: 'inherit' });
    
    const metrics: ProductionMetrics = {
      bundleAnalysis: analyzeBuildOutput(),
      coreWebVitals: await measureCoreWebVitals(),
      networkAnalysis: await analyzeNetworkRequests()
    };
    
    generateProductionAnalysisReport(metrics);
    
    // Save detailed results
    const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
    const filename = `production-analysis-${timestamp}.json`;
    const filepath = path.join(process.cwd(), 'scripts', 'performance', 'results', filename);
    
    fs.writeFileSync(filepath, JSON.stringify(metrics, null, 2));
    log(`\n📝 Detailed analysis saved to: ${filepath}`);
    
  } catch (err) {
    console.error('❌ Production analysis failed:', err);
    process.exit(1);
  }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch(console.error);
} 