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

function getLatestCommit(branch?: string): string {
  try {
    const cmd = branch ? `git rev-parse ${branch}` : 'git rev-parse HEAD';
    return execSync(cmd, { encoding: 'utf8' }).trim().substring(0, 8);
  } catch (err) {
    error(`Failed to get commit for ${branch || 'current branch'}`);
    process.exit(1);
  }
}

function getBranchInfo(branch: string): { commit: string; isUpToDate: boolean } {
  try {
    // Fetch latest from remote to ensure we have up-to-date info
    execSync('git fetch origin', { stdio: 'pipe' });
    
    const localCommit = getLatestCommit(branch);
    const remoteCommit = getLatestCommit(`origin/${branch}`);
    
    return {
      commit: localCommit,
      isUpToDate: localCommit === remoteCommit
    };
  } catch (err) {
    error(`Failed to get branch info for ${branch}`);
    process.exit(1);
  }
}

function verifyMainBranchState(): { commit: string; verified: boolean } {
  log('🔐 VERIFYING MAIN BRANCH STATE');
  console.log('='.repeat(50));
  
  try {
    // Get local and remote main branch info
    const mainInfo = getBranchInfo('main');
    
    log(`📋 Local main commit: ${mainInfo.commit}`);
    log(`🔄 Up to date with origin: ${mainInfo.isUpToDate ? '✅ YES' : '❌ NO'}`);
    
    if (!mainInfo.isUpToDate) {
      error('Local main branch is not up to date with origin/main');
      log('Please run: git checkout main && git pull origin main');
      process.exit(1);
    }
    
    // Additional verification: check recent commits to ensure we're on the expected main
    const recentCommits = execSync('git log main --oneline -5', { encoding: 'utf8' }).trim();
    log('\n📜 Recent main branch commits:');
    recentCommits.split('\n').forEach(commit => {
      log(`   ${commit}`);
    });
    
    // Verify this looks like the expected main branch structure
    if (!recentCommits.includes('Merge pull request') && !recentCommits.includes('feat:')) {
      console.log('\n⚠️  WARNING: Main branch commit history looks unusual');
      log('Please verify this is the correct main branch before proceeding');
    } else {
      success('Main branch appears to have expected commit structure');
    }
    
    return { commit: mainInfo.commit, verified: true };
    
  } catch (err) {
    error('Failed to verify main branch state');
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
    execSync(`npm run perf:dev "${branchName}"`, { stdio: 'inherit' });
    success(`Performance test completed for ${branchName}`);
  } catch (err) {
    error(`Performance test failed for ${branchName}`);
    throw err;
  }
}

function validateTestResults(branchName: string, expectedCommit: string): boolean {
  try {
    const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
    const files = fs.readdirSync(resultsDir).filter(f => f.endsWith('.json') && !f.includes('comparison'));
    
    // Find the most recent test file for this branch
    const branchFiles = files
      .filter(f => f.includes(branchName.replace('/', '-')))
      .map(f => ({ name: f, time: fs.statSync(path.join(resultsDir, f)).mtime }))
      .sort((a, b) => b.time.getTime() - a.time.getTime());
    
    if (branchFiles.length === 0) {
      error(`No test results found for ${branchName}`);
      return false;
    }
    
    const latestFile = branchFiles[0].name;
    const filePath = path.join(resultsDir, latestFile);
    const data = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    
    // Check if the file has version information
    if (data.version) {
      log(`📋 Test result verification for ${branchName}:`);
      log(`   🌿 Branch: ${data.version.branch}`);
      log(`   📝 Commit: ${data.version.commit}`);
      log(`   🛡️  Error boundaries: ${data.version.errorBoundaryExists ? '✅ Present' : '❌ Missing'}`);
      
      if (data.version.commit !== expectedCommit) {
        error(`Commit mismatch! Expected: ${expectedCommit}, Got: ${data.version.commit}`);
        return false;
      }
      
      success(`Test results verified for ${branchName}`);
      return true;
    } else {
      error(`Test results for ${branchName} missing version information`);
      return false;
    }
    
  } catch (err) {
    error(`Failed to validate test results for ${branchName}: ${err}`);
    return false;
  }
}

function compareResults(currentBranch: string, mainCommit: string): void {
  try {
    const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
    const files = fs.readdirSync(resultsDir).filter(f => f.endsWith('.json') && !f.includes('comparison'));
    
    // Find latest results for both branches
    const currentFiles = files.filter(f => f.includes(currentBranch.replace('/', '-')))
      .map(f => ({ name: f, time: fs.statSync(path.join(resultsDir, f)).mtime }))
      .sort((a, b) => b.time.getTime() - a.time.getTime());
    
    const mainFiles = files.filter(f => f.includes('main'))
      .map(f => ({ name: f, time: fs.statSync(path.join(resultsDir, f)).mtime }))
      .sort((a, b) => b.time.getTime() - a.time.getTime());
    
    if (currentFiles.length === 0 || mainFiles.length === 0) {
      error('Missing test results for comparison');
      return;
    }
    
    const currentData = JSON.parse(fs.readFileSync(path.join(resultsDir, currentFiles[0].name), 'utf8'));
    const mainData = JSON.parse(fs.readFileSync(path.join(resultsDir, mainFiles[0].name), 'utf8'));
    
    log('\n📊 PERFORMANCE COMPARISON RESULTS:');
    log('='.repeat(50));
    
    // Simple performance comparison
    if (currentData.results && mainData.results) {
      log(`\n🚀 Average Load Times:`);
      const currentAvg = currentData.results.reduce((sum: number, r: any) => sum + r.totalLoadTime, 0) / currentData.results.length;
      const mainAvg = mainData.results.reduce((sum: number, r: any) => sum + r.totalLoadTime, 0) / mainData.results.length;
      const improvement = ((mainAvg - currentAvg) / mainAvg * 100).toFixed(1);
      
      log(`   Main branch:     ${mainAvg.toFixed(0)}ms`);
      log(`   ${currentBranch}: ${currentAvg.toFixed(0)}ms`);
      log(`   Difference:      ${improvement}% ${parseFloat(improvement) > 0 ? '🟢 improvement' : '🔴 regression'}`);
    }
    
    success('Performance comparison completed!');
    
  } catch (err) {
    error(`Failed to generate comparison: ${err}`);
  }
}

async function main(): Promise<void> {
  const currentBranch = getCurrentBranch();
  
  log('ROBUST PERFORMANCE COMPARISON: Feature Branch vs Main');
  log('='.repeat(60));
  log(`Current branch: ${currentBranch}`);
  
  if (currentBranch === 'main') {
    error('You are currently on the main branch. Please switch to a feature branch first.');
    process.exit(1);
  }
  
  checkForUncommittedChanges();
  
  // Verify main branch state before starting
  const mainBranchInfo = verifyMainBranchState();
  const currentBranchCommit = getLatestCommit();
  
  log(`\n🔍 BRANCH VERIFICATION SUMMARY:`);
  log(`   Current branch: ${currentBranch} (${currentBranchCommit})`);
  log(`   Main branch: main (${mainBranchInfo.commit})`);
  log(`   Main verified: ${mainBranchInfo.verified ? '✅ YES' : '❌ NO'}`);
  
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
    
    // Validate feature branch test results
    if (!validateTestResults(currentBranch, currentBranchCommit)) {
      error('Feature branch test validation failed');
      process.exit(1);
    }
    
    // Kill server
    if (featureServer.pid) {
      process.kill(-featureServer.pid, 'SIGTERM');
    }
    killDevServer();
    
    // Switch to main
    log(`\n2️⃣ Switching to main branch...`);
    execSync('git checkout main', { stdio: 'inherit' });
    
    // Verify we're on the correct main commit
    const actualMainCommit = getLatestCommit();
    if (actualMainCommit !== mainBranchInfo.commit) {
      error(`Main branch commit changed! Expected: ${mainBranchInfo.commit}, Got: ${actualMainCommit}`);
      process.exit(1);
    }
    
    // Install dependencies for main
    log('Installing dependencies for main...');
    execSync('npm install', { stdio: 'inherit' });
    
    const mainServer = await startDevServer();
    await waitForServer();
    
    await runPerformanceTest('main');
    
    // Validate main branch test results
    if (!validateTestResults('main', mainBranchInfo.commit)) {
      error('Main branch test validation failed');
      process.exit(1);
    }
    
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
    compareResults(currentBranch, mainBranchInfo.commit);
    
    success('\n🎉 Robust performance comparison complete!');
    log(`\n📊 VERIFICATION SUMMARY:`);
    log(`   ✅ Main branch verified: commit ${mainBranchInfo.commit}`);
    log(`   ✅ Feature branch tested: ${currentBranch} commit ${currentBranchCommit}`);
    log(`   ✅ Version information validated for both branches`);
    log(`\nResults are available in: scripts/performance/results/`);
    log(`To view detailed analysis, check the latest comparison file.`);
    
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