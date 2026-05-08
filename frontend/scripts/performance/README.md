# Performance Testing Suite

This directory contains tools for measuring and comparing the performance impact of changes to the application.

## Primary Tool: Production Analysis

**`npm run perf`** - The main tool for feature performance evaluation
- Tests against optimized production builds
- Captures bundle, network, and browser timing signals from a production build
- Analyzes actual bundle sizes and chunk optimization
- Provides network performance metrics
- **Use this for all feature impact assessments**

Current limitation: `production-analysis.ts` approximates LCP from navigation timing and hard-codes CLS/FID to zero. Treat the output as regression-screening evidence, not as formal Core Web Vitals or Lighthouse evidence.

## Secondary Tools (Development Environment)

### Quick Development Testing
- **`perf:dev`** - Fast performance test on current development branch
- **`perf:compare`** - Quick comparison against main branch in dev mode

*Note: Development environment tests are useful for catching major regressions quickly, but should not be used for final performance decisions as they don't reflect production optimizations.*

## Analysis Tools
- **`perf:verify`** - Verify branch state and test result integrity

## Additional Utilities (Advanced Usage)

These utilities provide specialized performance analysis capabilities:

- **`compare-branches.ts`** - Generic branch comparison wrapper
- **`compare-latest.ts`** - Compare latest test results between branches
- **`compare.ts`** - Legacy error boundary performance comparison
- **`three-way-comparison.ts`** - Multi-branch performance analysis (baseline, main, feature)
- **`verify-results.ts`** - Inspect and validate test result files

To run these utilities:
```bash
npx tsx scripts/performance/[utility-name].ts
```

## Usage

### For Feature Development Workflow:
```bash
# 1. During development - quick check for major issues
npm run perf:dev

# 2. Before merging - authoritative performance analysis
npm run perf
```

### File Structure

Core Tools:
- `production-analysis.ts` - **Primary tool** for production performance testing
- `run-test.ts` & `test-runner.ts` - Development environment testing
- `compare-with-main.ts` - Development branch comparison
- `verify-branch-state.ts` - Branch verification utilities
- `types.ts` - TypeScript definitions

Additional Utilities:
- `compare-branches.ts` - Branch comparison wrapper
- `compare-latest.ts` - Latest results comparison
- `compare.ts` - Error boundary analysis
- `three-way-comparison.ts` - Multi-branch comparison
- `verify-results.ts` - Result file validation

Output:
- `results/` - Test output directory (gitignored)

## Key Principle

**Always use production analysis (`perf`) for performance decisions.** Development environment tests may show different results due to unoptimized bundles, dev server overhead, and missing production optimizations.

The production analysis:
- Builds your app with full optimizations
- Measures real bundle sizes after code splitting
- Captures browser timing signals from a production build
- Validates caching and compression behavior
