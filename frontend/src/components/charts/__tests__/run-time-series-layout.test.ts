import { describe, expect, it } from 'vitest';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import { PlotLayoutSchema } from '@/lib/validation/plot-layout.schema';
import {
  AXIS_NAME_ROOM_PX,
  axisLayout,
  axisTitle,
  markerSymbolFor,
  seriesColorFor,
  showMarkers,
  UNMEASURED_WIDTH_PX,
} from '../run-time-series-layout';
import { TEST_CHART_THEME } from './fixtures/chart-theme';

// Expected values read off the legacy Python (`get_adjusted_domain_and_y3_position.py`).
const DOMAIN_CASES: [number | null, AxisId[], number, number][] = [
  // The lookup is `width < bp.width`, so 1200 lands on the 1300 row.
  [1200, [1, 2, 3, 4], 0.82, 0.91],
  [1199, [1, 2, 3, 4], 0.8, 0.9],
  [50, [1, 2, 3, 4], 0.58, 0.79],
  [100, [1, 2, 3, 4], 0.6, 0.8],
  [10000, [1, 2, 3, 4], 0.94, 0.97],
  [600, [1, 2], 1, 1],
  [600, [2, 3], 0.82, 1],
  [600, [2, 4], 0.82, 0.82],
  [600, [1, 2, 3], 0.82, 1],
  [600, [1, 3, 4], 0.82, 0.82],
  [600, [2, 3, 4], 0.66, 0.82],
  [null, [1, 2], 1, 1],
  [null, [2, 4], 1, 1],
  [null, [3, 4], 0.925, 0.925],
  [null, [1, 2, 3], 0.925, 1],
  [null, [1, 3, 4], 0.925, 0.925],
  [null, [2, 3, 4], 0.85, 0.925],
  [null, [1, 2, 3, 4], 0.85, 0.925],
];

describe('axisLayout', () => {
  it.each(DOMAIN_CASES)(
    'reproduces the legacy domain at %s px with axes %j',
    (width, usedAxes, domainRight, y3Position) => {
      const pixels = width ?? UNMEASURED_WIDTH_PX;
      const room = Math.min(AXIS_NAME_ROOM_PX, pixels / 4);
      const plotWidth = pixels - 2 * room;
      const layout = axisLayout(width, usedAxes);

      expect(layout.gridLeft).toBe(room);
      expect(layout.gridRight).toBeCloseTo((1 - domainRight) * plotWidth + room, 6);
      expect(layout.positions[3].offset).toBeCloseTo((y3Position - domainRight) * plotWidth, 6);
      expect(layout.positions[4].offset).toBeCloseTo((1 - domainRight) * plotWidth, 6);
    }
  );

  it('converts the 1200px four-axis case to known pixel margins', () => {
    const layout = axisLayout(1200, [1, 2, 3, 4]);

    expect(layout.gridLeft).toBe(60);
    expect(layout.gridRight).toBeCloseTo(254.4, 5);
    expect(layout.positions[3].offset).toBeCloseTo(97.2, 5);
    expect(layout.positions[4].offset).toBeCloseTo(194.4, 5);
  });

  it('anchors y1 left and y2 at the plot edge', () => {
    const layout = axisLayout(1200, [1, 2, 3, 4]);

    expect(layout.positions[1]).toEqual({ position: 'left', offset: 0 });
    expect(layout.positions[2]).toEqual({ position: 'right', offset: 0 });
    expect(layout.positions[3].position).toBe('right');
    expect(layout.positions[4].position).toBe('right');
  });

  it.each([
    [358, [1] as AxisId[]],
    [null, [1] as AxisId[]],
    [1200, [] as AxisId[]],
  ])(
    'reserves no axis-name room on the right at %s px when nothing is drawn there',
    (width, usedAxes) => {
      const layout = axisLayout(width, usedAxes);

      expect(layout.gridLeft).toBe(60);
      expect(layout.gridRight).toBe(16);
    }
  );

  it('keeps the right axis-name room for a lone right axis', () => {
    expect(axisLayout(358, [2]).gridRight).toBe(60);
  });

  it.each([40, 50, 100, 240, 1200])('keeps the grid margins inside a %ipx container', (width) => {
    const layout = axisLayout(width, [1, 2, 3, 4]);

    expect(layout.gridLeft + layout.gridRight).toBeLessThan(width);
    expect(layout.positions[4].offset).toBeGreaterThanOrEqual(0);
  });
});

describe('seriesColorFor', () => {
  it('cycles the slots past the last one', () => {
    expect(seriesColorFor(0, TEST_CHART_THEME)).toBe(TEST_CHART_THEME.series[0]);
    expect(seriesColorFor(TEST_CHART_THEME.series.length, TEST_CHART_THEME)).toBe(
      TEST_CHART_THEME.series[0]
    );
  });
});

describe('markerSymbolFor', () => {
  it('cycles the symbol list within an axis', () => {
    const symbols = [0, 1, 2, 3, 4, 5, 6].map((index) => markerSymbolFor(0, index));

    expect(symbols).toEqual(['circle', 'rect', 'triangle', 'diamond', 'pin', 'arrow', 'circle']);
  });

  it('starts each axis on a different symbol', () => {
    expect([0, 1, 2, 3].map((axis) => markerSymbolFor(axis, 0))).toEqual([
      'circle',
      'rect',
      'triangle',
      'diamond',
    ]);
  });
});

describe('showMarkers', () => {
  it.each([
    [50, true],
    [51, false],
  ])('returns %s -> %s', (count, expected) => {
    expect(showMarkers(count)).toBe(expected);
  });
});

describe('axisTitle', () => {
  it('names a single-variable axis with its unit in parentheses', () => {
    expect(axisTitle({ id: 3, unit: 'AU', variables: ['OD600'] })).toBe('OD600 (AU)');

    // #537: a display name that already ends in its own unit is not given a second copy.
    expect(
      axisTitle(
        { id: 3, unit: 'RPM', variables: ['AGITATION'] },
        new Map([['AGITATION', 'Agitation (RPM)']])
      )
    ).toBe('Agitation (RPM)');
  });

  it('lists names on a mixed axis and elides after three', () => {
    expect(
      axisTitle({ id: 4, unit: '°C', variables: ['TEMP', 'GLC', 'AGITATION', 'RPM'], mixed: true })
    ).toBe('TEMP, GLC, AGITATION, …');
  });

  it('lists names without eliding while three or fewer fit', () => {
    expect(axisTitle({ id: 4, unit: null, variables: ['TEMP', 'GLC'] })).toBe('TEMP, GLC');
  });
});

describe('PlotLayoutSchema', () => {
  const axis = { id: 1, unit: '%', variables: ['DO'] };

  it.each([
    ['a fifth axis', { axes: [axis, axis, axis, axis, axis], hidden: [] }],
    ['an axis id outside 1-4', { axes: [{ ...axis, id: 5 }], hidden: [] }],
    ['an empty unit', { axes: [{ ...axis, unit: '' }], hidden: [] }],
    ['an empty variable name', { axes: [{ ...axis, variables: [''] }], hidden: [] }],
  ])('rejects %s', (_name, layout) => {
    expect(PlotLayoutSchema.safeParse(layout).success).toBe(false);
  });

  it('accepts a null unit, which is how an unitless axis is stored', () => {
    expect(
      PlotLayoutSchema.safeParse({ axes: [{ ...axis, unit: null }], hidden: [] }).success
    ).toBe(true);
  });
});
