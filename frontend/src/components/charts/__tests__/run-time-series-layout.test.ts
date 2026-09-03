import { describe, expect, it } from 'vitest';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import { PlotLayoutSchema } from '@/lib/validation/plot-layout.schema';
import {
  AXIS_NAME_ROOM_PX,
  axisLayout,
  axisTitle,
  drawnAxes,
  markerSymbolFor,
  seriesColorFor,
  showMarkers,
  UNMEASURED_WIDTH_PX,
} from '../run-time-series-layout';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun, singleUnitRun } from './fixtures/synthetic-runs';

// Expected values read off the legacy Python (`get_adjusted_domain_and_y3_position.py`).
const DOMAIN_CASES: Array<{
  name: string;
  width: number | null;
  usedAxes: AxisId[];
  domainRight: number;
  y3Position: number;
}> = [
  // The lookup is `width < bp.width`, so 1200 lands on the 1300 row.
  {
    name: '1200px, four axes',
    width: 1200,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.82,
    y3Position: 0.91,
  },
  {
    name: '1199px, four axes',
    width: 1199,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.8,
    y3Position: 0.9,
  },
  {
    name: 'first row, four axes',
    width: 50,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.58,
    y3Position: 0.79,
  },
  {
    name: 'exactly 100px, four axes',
    width: 100,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.6,
    y3Position: 0.8,
  },
  {
    name: 'beyond the table, four axes',
    width: 10000,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.94,
    y3Position: 0.97,
  },
  { name: '600px, one axis', width: 600, usedAxes: [1], domainRight: 1, y3Position: 1 },
  { name: '600px, y1 and y2', width: 600, usedAxes: [1, 2], domainRight: 1, y3Position: 1 },
  { name: '600px, y2 and y3', width: 600, usedAxes: [2, 3], domainRight: 0.82, y3Position: 1 },
  { name: '600px, y2 and y4', width: 600, usedAxes: [2, 4], domainRight: 0.82, y3Position: 0.82 },
  { name: '600px, y1 y2 y3', width: 600, usedAxes: [1, 2, 3], domainRight: 0.82, y3Position: 1 },
  { name: '600px, y1 y3 y4', width: 600, usedAxes: [1, 3, 4], domainRight: 0.82, y3Position: 0.82 },
  { name: '600px, y2 y3 y4', width: 600, usedAxes: [2, 3, 4], domainRight: 0.66, y3Position: 0.82 },
  { name: 'unmeasured, one axis', width: null, usedAxes: [1], domainRight: 1, y3Position: 1 },
  { name: 'unmeasured, y1 and y2', width: null, usedAxes: [1, 2], domainRight: 1, y3Position: 1 },
  { name: 'unmeasured, y2 and y4', width: null, usedAxes: [2, 4], domainRight: 1, y3Position: 1 },
  {
    name: 'unmeasured, y3 and y4',
    width: null,
    usedAxes: [3, 4],
    domainRight: 0.925,
    y3Position: 0.925,
  },
  {
    name: 'unmeasured, y1 y2 y3',
    width: null,
    usedAxes: [1, 2, 3],
    domainRight: 0.925,
    y3Position: 1,
  },
  {
    name: 'unmeasured, y1 y3 y4',
    width: null,
    usedAxes: [1, 3, 4],
    domainRight: 0.925,
    y3Position: 0.925,
  },
  {
    name: 'unmeasured, y2 y3 y4',
    width: null,
    usedAxes: [2, 3, 4],
    domainRight: 0.85,
    y3Position: 0.925,
  },
  {
    name: 'unmeasured, four axes',
    width: null,
    usedAxes: [1, 2, 3, 4],
    domainRight: 0.85,
    y3Position: 0.925,
  },
];

describe('axisLayout', () => {
  it.each(DOMAIN_CASES)('reproduces the legacy domain and y3 position for $name', ({
    width,
    usedAxes,
    domainRight,
    y3Position,
  }) => {
    const pixels = width ?? UNMEASURED_WIDTH_PX;
    const room = Math.min(AXIS_NAME_ROOM_PX, pixels / 4);
    const plotWidth = pixels - 2 * room;
    const layout = axisLayout(width, usedAxes);

    expect(layout.gridLeft).toBe(room);
    expect(layout.gridRight).toBeCloseTo((1 - domainRight) * plotWidth + room, 6);
    expect(layout.positions[3].offset).toBeCloseTo((y3Position - domainRight) * plotWidth, 6);
    expect(layout.positions[4].offset).toBeCloseTo((1 - domainRight) * plotWidth, 6);
  });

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

  it('leaves no right gutter beyond the name reserve for a single axis', () => {
    expect(axisLayout(1200, [1]).gridRight).toBe(AXIS_NAME_ROOM_PX);
  });

  it('falls back to the full width when no axis is in use', () => {
    expect(axisLayout(1200, []).gridRight).toBe(AXIS_NAME_ROOM_PX);
  });

  it.each([40, 50, 100, 240, 1200])('keeps the grid margins inside a %ipx container', (width) => {
    const layout = axisLayout(width, [1, 2, 3, 4]);

    expect(layout.gridLeft + layout.gridRight).toBeLessThan(width);
    expect(layout.positions[4].offset).toBeGreaterThanOrEqual(0);
  });
});

describe('drawnAxes', () => {
  it('drops an axis whose every variable is hidden', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);

    expect(drawnAxes({ ...layout, hidden: ['pH'] }).map((axis) => axis.unit)).toEqual([
      '%',
      'AU',
      '°C',
    ]);
  });

  it('keeps an axis that still has one visible variable, without it', () => {
    const layout = defaultAxisAssignment(singleUnitRun.variables);
    const [axis, ...rest] = drawnAxes({ ...layout, hidden: ['DO'] });

    expect(rest).toEqual([]);
    expect(axis.variables).toEqual(['CO2']);
  });

  it('keeps the stored axes when every variable is hidden', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const hidden = fourUnitRun.variables.map((variable) => variable.variable_name);

    expect(drawnAxes({ ...layout, hidden })).toEqual(layout.axes);
  });
});

describe('seriesColorFor', () => {
  it('cycles the slots past the last one', () => {
    expect(seriesColorFor(0, TEST_CHART_THEME)).toBe(TEST_CHART_THEME.series[0]);
    expect(seriesColorFor(TEST_CHART_THEME.series.length, TEST_CHART_THEME)).toBe(
      TEST_CHART_THEME.series[0]
    );
  });

  it('takes its colours from the theme it is handed', () => {
    expect(seriesColorFor(0, TEST_DARK_CHART_THEME)).not.toBe(seriesColorFor(0, TEST_CHART_THEME));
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
    [0, true],
    [50, true],
    [51, false],
    [500, false],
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

  it('names a shared-unit axis by the unit alone', () => {
    expect(axisTitle({ id: 1, unit: '%', variables: ['DO', 'CO2'] })).toBe('%');
  });

  it('prefers display names over stored variable identities', () => {
    const displayNames = new Map([['OD600', 'Optical density']]);

    expect(axisTitle({ id: 3, unit: 'AU', variables: ['OD600'] }, displayNames)).toBe(
      'Optical density (AU)'
    );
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
