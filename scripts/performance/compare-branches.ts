#!/usr/bin/env tsx

import { generateComparison } from './compare.js';

function main(): void {
  console.log('🔍 Performance Branch Comparison');
  console.log('='.repeat(50));
  
  try {
    generateComparison();
  } catch (error) {
    console.error('❌ Performance comparison failed:', error);
    process.exit(1);
  }
}

main(); 