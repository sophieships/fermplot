#!/usr/bin/env tsx

import { execSync, spawn, ChildProcess } from 'child_process';
import fs from 'fs';
import path from 'path';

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
  } catch (err) {
    error('Failed to get current branch');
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
  } catch (err) {
    error('Failed to check git status');
    process.exit(1);
  }
}

function checkDevServerRunning(): boolean {
  try {
    execSync('curl -s http://localhost:3000 > /dev/null', { encoding: 'utf8' });
    return true;
  } catch (err) {
    return false;
  }
}

function killDevServer(): void {
  try {
    execSync('pkill -f "next dev" || true', { stdio: 'inherit' });
    // Wait a moment for processes to clean up
    execSync('sleep 2');
  } catch (err) {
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
    
    // Timeout after 60 seconds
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

async function runPerformanceTest(branchName: string): Promise<void> {
  log(`Running performance test for ${branchName}...`);
  
  try {
    execSync(`npm run perf:test "${branchName}"`, { stdio: 'inherit' });
    success(`Performance test completed for ${branchName}`);
  } catch (err) {
    error(`Performance test failed for ${branchName}`);
    throw err;
  }
}

async function main(): Promise<void> {
  const currentBranch = getCurrentBranch();
  
  log('Performance Comparison: Feature Branch vs Main');
  log('='.repeat(50));
  log(`Current branch: ${currentBranch}`);
  
  if (currentBranch === 'main') {
    error('You are currently on the main branch. Please switch to a feature branch first.');
    process.exit(1);
  }
  
  checkForUncommittedChanges();
  
  try {
    // Kill any existing dev server
    killDevServer();
    
    // Test current feature branch
    log(`\n1️⃣ Testing current branch: ${currentBranch}`);
    
    // Install dependencies for current branch
    log('Installing dependencies...');
    execSync('npm install', { stdio: 'inherit' });
    
    const featureServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTest(currentBranch);
    
    // Kill server
    if (featureServer.pid) {
      process.kill(-featureServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Switch to main
    log(`\n2️⃣ Switching to main branch...`);
    execSync('git checkout main', { stdio: 'inherit' });
    
    // Install dependencies for main
    log('Installing dependencies for main...');
    execSync('npm install', { stdio: 'inherit' });
    
    const mainServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTest('main');
    
    // Kill server
    if (mainServer.pid) {
      process.kill(-mainServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Switch back to feature branch
    log(`\n3️⃣ Switching back to ${currentBranch}...`);
    execSync(`git checkout ${currentBranch}`, { stdio: 'inherit' });
    
    // Run comparison
    log('\n4️⃣ Generating performance comparison...');
    
    // We need to temporarily rename the files for comparison
    const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
    
    if (!fs.existsSync(resultsDir)) {
      error('Results directory not found');
      process.exit(1);
    }
    
    const files = fs.readdirSync(resultsDir);
    
    const featureFile = files.find(f => f.includes(currentBranch.replace('/', '-')) && f.endsWith('.json'));
    const mainFile = files.find(f => f.includes('main') && f.endsWith('.json'));
    
    if (featureFile && mainFile) {
      // Create temporary renamed files for comparison
      const featureData = fs.readFileSync(path.join(resultsDir, featureFile), 'utf8');
      const mainData = fs.readFileSync(path.join(resultsDir, mainFile), 'utf8');
      
      const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
      const tempFeatureName = `performance-with-error-boundaries-${timestamp}.json`;
      const tempMainName = `performance-pre-error-boundaries-${timestamp}.json`;
      
      fs.writeFileSync(path.join(resultsDir, tempFeatureName), featureData);
      fs.writeFileSync(path.join(resultsDir, tempMainName), mainData);
      
      // Run comparison
      execSync('npm run perf:compare', { stdio: 'inherit' });
      
      // Clean up temporary files
      fs.unlinkSync(path.join(resultsDir, tempFeatureName));
      fs.unlinkSync(path.join(resultsDir, tempMainName));
    } else {
      error('Could not find performance test results for comparison');
      console.log('Available files:', files.filter(f => f.endsWith('.json')));
      process.exit(1);
    }
    
    success('\n🎉 Performance comparison complete!');
    log(`\nResults are available in: scripts/performance/results/`);
    log(`\nTo view detailed analysis, check the latest comparison file.`);
    
  } catch (err) {
    const errorMessage = err instanceof Error ? err.message : 'Unknown error';
    error(`Performance comparison failed: ${errorMessage}`);
    
    // Ensure we're back on the original branch
    try {
      execSync(`git checkout ${currentBranch}`, { stdio: 'inherit' });
    } catch (checkoutErr) {
      const checkoutError = checkoutErr instanceof Error ? checkoutErr.message : 'Unknown checkout error';
      error(`Failed to switch back to ${currentBranch}: ${checkoutError}`);
    }
    
    process.exit(1);
  }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch(console.error);
} 