import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// #449: `lazyUpdate` moves ECharts' render pass off setOption and onto a later
// zrender frame. zrender's wakeUp() starts the animation loop without setting
// _needsRefresh, so the pending pass rides on a frame event that may never
// usefully arrive and the loop sleeps after 10 still frames. The chart is left
// showing a stale frame -- axes and legend from an earlier pass, no series.
//
// It bit four charts before anyone noticed, and the per-component prop
// assertions cannot see a fifth. Nothing in a built option or an isolated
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

  it('finds the chart components it is meant to guard', () => {
    const charts = files.filter((f) => readFileSync(f, 'utf8').includes('ReactEChartsCore'));

    expect(charts.length).toBeGreaterThanOrEqual(4);
  });

  // Matches the JSX prop, not the identifier, so the comments explaining why it
  // is absent do not read as violations.
  it('never defers the render pass with lazyUpdate', () => {
    const offenders = files
      .filter((f) => /lazyUpdate\s*=/.test(readFileSync(f, 'utf8')))
      .map((f) => path.relative(SRC, f));

    expect(offenders).toEqual([]);
  });
});
