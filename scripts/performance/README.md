# Performance Testing Suite

This directory contains tools for measuring and comparing the performance impact of changes to the application.

## Available Scripts

Run these from the project root using `npm run <script>`:

### Core Testing
- **`perf:test`** - Run performance tests on the current branch
  - Usage: `npm run perf:test [version-name]`
  - Generates timestamped results in `results/` directory

### Comparison Tools
- **`perf:compare:main`** - Compare current branch performance against main branch
  - Automatically switches branches and runs tests
  - Provides detailed performance impact analysis

- **`perf:compare:latest`** - Compare the most recent test results
  - Uses the latest results files from `results/` directory
  - Includes version verification and branch validation

- **`perf:compare:three-way`** - Comprehensive comparison across baseline, main, and feature branches
  - Tests multiple branches automatically
  - Provides historical context for performance changes

### Analysis Tools
- **`perf:production`** - Analyze performance of the deployed production application
  - Tests against live production URLs
  - Useful for validating deployment performance

- **`perf:verify:branches`** - Verify branch state and test result integrity
  - Checks git branch information
  - Validates test result files and their metadata

## File Structure

### Core Files
- `run-test.ts` - Main test runner using Puppeteer
- `test-runner.ts` - Core testing logic and metrics collection
- `types.ts` - TypeScript type definitions

### Comparison Tools
- `compare-with-main.ts` - Main branch comparison logic
- `compare-latest.ts` - Latest results comparison with verification
- `three-way-comparison.ts` - Multi-branch testing orchestration

### Analysis Tools
- `production-analysis.ts` - Production environment testing
- `verify-branch-state.ts` - Branch and result verification

### Results
- `results/` - Directory for test output (gitignored except for analysis files)
- `results/final-performance-analysis.md` - Preserved analysis documentation

## Usage Examples

```bash
# Test current branch
npm run perf:test

# Compare with main branch
npm run perf:compare:main

# Verify latest test results
npm run perf:compare:latest

# Run comprehensive three-way comparison
npm run perf:compare:three-way

# Test production performance
npm run perf:production

# Verify branch state before testing
npm run perf:verify:branches
```

## Notes

- All test results are automatically timestamped and saved to `results/`
- The `results/` directory is gitignored to prevent accumulation of test artifacts
- Tests require a running development server on `localhost:3000`
- Some tools automatically manage git branch switching and server restarts 