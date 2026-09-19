import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// #449: `lazyUpdate` parks setOption until a frame arrives (echarts/lib/core/echarts.js:396);
// when none does, the canvas keeps the previous frame. Only a source scan catches new call sites.
const SRC = path.resolve(__dirname, '../../..');

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sourceFiles(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

describe('ECharts render props', () => {
  const files = sourceFiles(SRC);

  // Pinned rather than bounded, so adding or deleting a chart trips this.
  it('finds the chart files it is meant to guard', () => {
    const charts = files.filter((f) => readFileSync(f, 'utf8').includes('ReactEChartsCore'));

    expect(charts).toHaveLength(6);
  });

  // `[=:]` covers the JSX prop and the setOption object form. Bare mentions pass, so a
  // comment naming the ban is not a violation; the scan skips __tests__ for the same reason.
  it('never defers the render pass with lazyUpdate', () => {
    const offenders = files
      .filter((f) => /lazyUpdate\s*[=:]/.test(readFileSync(f, 'utf8')))
      .map((f) => path.relative(SRC, f));

    expect(offenders).toEqual([]);
  });
});
