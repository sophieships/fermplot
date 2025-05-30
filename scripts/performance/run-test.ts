#!/usr/bin/env tsx

import { runPerformanceTest } from './test-runner.js';

async function main(): Promise<void> {
  const version = process.argv[2] || 'unknown';
  
  if (!version || version === 'unknown') {
    console.error('❌ Please provide a version name');
    console.log('Usage: npm run perf:test <version-name>');
    console.log('Example: npm run perf:test feat/my-feature');
    process.exit(1);
  }
  
  console.log(`🔍 Performance Testing for ${version} version`);
  console.log('='.repeat(50));
  
  try {
    await runPerformanceTest(version);
  } catch (error) {
    console.error('❌ Performance test failed:', error);
    process.exit(1);
  }
}

main().catch(console.error); 