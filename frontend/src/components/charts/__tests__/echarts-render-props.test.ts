import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// #449: `lazyUpdate` makes setOption park the work in PENDING_UPDATE and call
// wakeUp() rather than run it (echarts/lib/core/echarts.js:396), so the render
// depends on a frame arriving and completing. When it does not, the canvas keeps
// showing an earlier frame -- axes and legend, no series.
//
// It bit four charts before anyone noticed, and the per-component prop
// assertions cannot see the next one. Nothing in a built option or an isolated
// setOption reproduces it -- the SVG tests bypass React and the prop entirely --
// so a source scan is the only guard that scales to new call sites.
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

  // Three files hold the four chart components, down one more since #472 deleted the
  // file-scoped realtime chart with the rest of the `?file=` analysis UI. Pinned rather than
  // bounded so that deleting a chart trips this and the number gets re-examined.
  it('finds the chart files it is meant to guard', () => {
    const charts = files.filter((f) => readFileSync(f, 'utf8').includes('ReactEChartsCore'));

    expect(charts).toHaveLength(3);
  });

  // `[=:]` covers both spellings: the JSX prop and the object form that
  // setOption(option, { lazyUpdate: true }) takes, which strands the paint the
  // same way. Bare mentions still pass, so the comments explaining the ban --
  // including the one above -- do not read as violations, which is also why the
  // scan skips __tests__.
  it('never defers the render pass with lazyUpdate', () => {
    const offenders = files
      .filter((f) => /lazyUpdate\s*[=:]/.test(readFileSync(f, 'utf8')))
      .map((f) => path.relative(SRC, f));

    expect(offenders).toEqual([]);
  });
});
