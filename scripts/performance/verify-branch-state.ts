#!/usr/bin/env tsx

import { execSync } from 'child_process';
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

function getBranchInfo(branch: string): { commit: string; isUpToDate: boolean; exists: boolean } {
  try {
    // Check if branch exists locally
    try {
      execSync(`git show-ref --verify --quiet refs/heads/${branch}`, { stdio: 'pipe' });
    } catch {
      return { commit: '', isUpToDate: false, exists: false };
    }

    // Fetch latest from remote to ensure we have up-to-date info
    execSync('git fetch origin', { stdio: 'pipe' });
    
    const localCommit = getLatestCommit(branch);
    let remoteCommit = '';
    let isUpToDate = true;
    
    try {
      remoteCommit = getLatestCommit(`origin/${branch}`);
      isUpToDate = localCommit === remoteCommit;
    } catch {
      // Remote branch might not exist
      isUpToDate = false;
    }
    
    return {
      commit: localCommit,
      isUpToDate,
      exists: true
    };
  } catch (err) {
    error(`Failed to get branch info for ${branch}`);
    return { commit: '', isUpToDate: false, exists: false };
  }
}

function getCommitDetails(commit: string): { message: string; author: string; date: string } {
  try {
    const message = execSync(`git log --format=%s -n 1 ${commit}`, { encoding: 'utf8' }).trim();
    const author = execSync(`git log --format=%an -n 1 ${commit}`, { encoding: 'utf8' }).trim();
    const date = execSync(`git log --format=%ai -n 1 ${commit}`, { encoding: 'utf8' }).trim();
    
    return { message, author, date };
  } catch {
    return { message: 'Unknown', author: 'Unknown', date: 'Unknown' };
  }
}

function analyzeRecentHistory(): void {
  log('\n📜 RECENT GIT HISTORY ANALYSIS');
  console.log('='.repeat(50));
  
  try {
    // Get recent commits on main
    const mainCommits = execSync('git log main --oneline -5', { encoding: 'utf8' }).trim();
    log('Recent main branch commits:');
    mainCommits.split('\n').forEach(commit => {
      log(`   ${commit}`);
    });
    
    // Get recent commits on current branch if different from main
    const currentBranch = getCurrentBranch();
    if (currentBranch !== 'main') {
      log(`\nRecent ${currentBranch} commits:`);
      const featureCommits = execSync(`git log ${currentBranch} --oneline -5`, { encoding: 'utf8' }).trim();
      featureCommits.split('\n').forEach(commit => {
        log(`   ${commit}`);
      });
      
      // Show merge base
      try {
        const mergeBase = execSync(`git merge-base main ${currentBranch}`, { encoding: 'utf8' }).trim().substring(0, 8);
        const mergeBaseDetails = getCommitDetails(mergeBase);
        log(`\n🔗 Merge base with main: ${mergeBase}`);
        log(`   ${mergeBaseDetails.message}`);
        log(`   ${mergeBaseDetails.date}`);
      } catch {
        log('\n🔗 Could not determine merge base with main');
      }
    }
    
  } catch (err) {
    error('Failed to analyze git history');
  }
}

function checkErrorBoundaryStatus(branch?: string): { exists: boolean; details: string } {
  try {
    // If checking a different branch, temporarily switch
    const currentBranch = getCurrentBranch();
    let switchedBranch = false;
    
    if (branch && branch !== currentBranch) {
      try {
        execSync(`git checkout ${branch}`, { stdio: 'pipe' });
        switchedBranch = true;
      } catch {
        return { exists: false, details: `Could not switch to branch ${branch}` };
      }
    }
    
    const layoutPath = path.join(process.cwd(), 'src', 'app', 'layout.tsx');
    
    if (!fs.existsSync(layoutPath)) {
      if (switchedBranch) {
        execSync(`git checkout ${currentBranch}`, { stdio: 'pipe' });
      }
      return { exists: false, details: 'layout.tsx not found' };
    }
    
    const layoutContent = fs.readFileSync(layoutPath, 'utf8');
    const hasErrorBoundary = layoutContent.includes('FeatureErrorBoundary');
    
    // Switch back if needed
    if (switchedBranch) {
      execSync(`git checkout ${currentBranch}`, { stdio: 'pipe' });
    }
    
    return { 
      exists: hasErrorBoundary, 
      details: hasErrorBoundary ? 'FeatureErrorBoundary found in layout.tsx' : 'No FeatureErrorBoundary in layout.tsx'
    };
    
  } catch (err) {
    return { exists: false, details: `Error checking: ${err}` };
  }
}

function checkPerformanceTestResults(): void {
  log('\n📊 PERFORMANCE TEST RESULTS ANALYSIS');
  console.log('='.repeat(50));
  
  const resultsDir = path.join(process.cwd(), 'scripts', 'performance', 'results');
  
  if (!fs.existsSync(resultsDir)) {
    error('Results directory not found');
    return;
  }
  
  const files = fs.readdirSync(resultsDir)
    .filter(f => f.endsWith('.json') && !f.includes('comparison'))
    .map(f => ({ 
      name: f, 
      time: fs.statSync(path.join(resultsDir, f)).mtime,
      path: path.join(resultsDir, f)
    }))
    .sort((a, b) => b.time.getTime() - a.time.getTime());
  
  log(`Found ${files.length} performance test result files`);
  
  // Check the 5 most recent files
  const recentFiles = files.slice(0, 5);
  
  log('\nMost recent test results:');
  recentFiles.forEach((file, index) => {
    try {
      const data = JSON.parse(fs.readFileSync(file.path, 'utf8'));
      const dateStr = file.time.toISOString().split('T')[0];
      const timeStr = file.time.toTimeString().split(' ')[0];
      
      if (data.version) {
        log(`${index + 1}. ${file.name}`);
        log(`   📅 ${dateStr} ${timeStr}`);
        log(`   🌿 Branch: ${data.version.branch}`);
        log(`   📝 Commit: ${data.version.commit}`);
        log(`   🛡️  Error boundaries: ${data.version.errorBoundaryExists ? '✅' : '❌'}`);
      } else {
        log(`${index + 1}. ${file.name} (legacy format - no version info)`);
        log(`   📅 ${dateStr} ${timeStr}`);
      }
      log('');
    } catch (err) {
      log(`${index + 1}. ${file.name} (could not parse)`);
    }
  });
}

function main(): void {
  console.log('🔍 BRANCH STATE VERIFICATION');
  console.log('='.repeat(60));
  
  const currentBranch = getCurrentBranch();
  log(`Current branch: ${currentBranch}`);
  
  // Check main branch state
  log('\n🏠 MAIN BRANCH VERIFICATION');
  console.log('-'.repeat(40));
  
  const mainInfo = getBranchInfo('main');
  if (!mainInfo.exists) {
    error('Main branch does not exist locally');
  } else {
    const mainDetails = getCommitDetails(mainInfo.commit);
    log(`Local commit: ${mainInfo.commit}`);
    log(`Up to date with origin: ${mainInfo.isUpToDate ? '✅ YES' : '❌ NO'}`);
    log(`Latest commit: ${mainDetails.message}`);
    log(`Author: ${mainDetails.author}`);
    log(`Date: ${mainDetails.date}`);
    
    if (!mainInfo.isUpToDate) {
      error('Main branch is not up to date with origin');
      log('Run: git checkout main && git pull origin main');
    }
  }
  
  // Check current branch if different from main
  if (currentBranch !== 'main') {
    log(`\n🌿 CURRENT BRANCH (${currentBranch.toUpperCase()}) VERIFICATION`);
    console.log('-'.repeat(40));
    
    const currentInfo = getBranchInfo(currentBranch);
    if (!currentInfo.exists) {
      error('Current branch information could not be retrieved');
    } else {
      const currentDetails = getCommitDetails(currentInfo.commit);
      log(`Local commit: ${currentInfo.commit}`);
      log(`Up to date with origin: ${currentInfo.isUpToDate ? '✅ YES' : '❌ NO'}`);
      log(`Latest commit: ${currentDetails.message}`);
      log(`Author: ${currentDetails.author}`);
      log(`Date: ${currentDetails.date}`);
    }
  }
  
  // Check error boundary status on different branches
  log('\n🛡️  ERROR BOUNDARY STATUS');
  console.log('-'.repeat(40));
  
  const currentBoundaryStatus = checkErrorBoundaryStatus();
  log(`Current branch (${currentBranch}): ${currentBoundaryStatus.exists ? '✅ Present' : '❌ Missing'}`);
  log(`   ${currentBoundaryStatus.details}`);
  
  if (currentBranch !== 'main') {
    const mainBoundaryStatus = checkErrorBoundaryStatus('main');
    log(`Main branch: ${mainBoundaryStatus.exists ? '✅ Present' : '❌ Missing'}`);
    log(`   ${mainBoundaryStatus.details}`);
    
    if (currentBoundaryStatus.exists === mainBoundaryStatus.exists) {
      console.log('\n⚠️  WARNING: Both branches have the same error boundary status!');
      log('This may indicate an issue with the feature implementation or branch setup.');
    } else {
      success('Error boundary status differs between branches as expected');
    }
  }
  
  // Analyze git history
  analyzeRecentHistory();
  
  // Check performance test results
  checkPerformanceTestResults();
  
  console.log('\n🎯 VERIFICATION SUMMARY');
  console.log('='.repeat(50));
  
  if (currentBranch === 'main') {
    success('Currently on main branch');
  } else {
    success(`Currently on feature branch: ${currentBranch}`);
  }
  
  if (mainInfo.exists && mainInfo.isUpToDate) {
    success('Main branch is up to date');
  } else {
    error('Main branch needs attention');
  }
  
  success('Branch state verification complete');
  
  log('\n💡 NEXT STEPS:');
  if (currentBranch !== 'main') {
    log('1. Run performance comparison: npm run perf:compare:main');
  } else {
    log('1. Switch to a feature branch to run performance comparison');
  }
  log('2. Check the latest comparison results in scripts/performance/results/');
}

if (import.meta.url === `file://${process.argv[1]}`) {
  main();
} 