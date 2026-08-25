import { describe, expect, it } from 'vitest';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import { PlotLayoutSchema } from '@/lib/validation/plot-layout.schema';
import {
  AXIS_NAME_ROOM_PX,
  axisLayout,
  axisTitle,
  defaultAxisAssignment,
  drawnAxes,
  groupVariablesByUnit,
  markerSymbolFor,
  seriesColorFor,
  showMarkers,
  UNMEASURED_WIDTH_PX,
} from '../run-time-series-layout';
import { TEST_CHART_THEME, TEST_DARK_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun, singleUnitRun, sixUnitRun } from './fixtures/synthetic-runs';

// Expected values read straight off the legacy Python
// (`get_adjusted_domain_and_y3_position.py`) for the breakpoint table in
// `constants.py`. `domainRight` is the Plotly x-domain's right edge and
// `y3Position` the figure fraction y3 was pinned to. The gutter and the y3/y4
// offsets are derived from those two and the width; the grid's left margin and
// the y1/y2 placements are constants and are asserted separately.
const DOMAIN_CASES: Array<{
  name: string;
  width: number | null;
  usedAxes: AxisId[];
  domainRight: number;
  y3Position: number;
}> = [
  // The breakpoint lookup is `width < bp.width`, so 1200 lands on the 1300 row
  // and only a width below 1200 gets the 1200 row's 0.8 / 0.9.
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
  // Past the last row the legacy fell back to it rather than extrapolating.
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
  // Legacy quirk worth pinning: unmeasured, y2-without-y1 keeps the full width,
  // where the same pair under a measured width shrinks to bp.domains[0].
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
    // The legacy fractions apply to what is left once both name reserves are
    // taken out; the reserve is then added back as grid margin.
    const room = Math.min(AXIS_NAME_ROOM_PX, pixels / 4);
    const plotWidth = pixels - 2 * room;
    const layout = axisLayout(width, usedAxes);

    expect(layout.gridLeft).toBe(room);
    expect(layout.gridRight).toBeCloseTo((1 - domainRight) * plotWidth + room, 6);
    expect(layout.positions[3].offset).toBeCloseTo((y3Position - domainRight) * plotWidth, 6);
    expect(layout.positions[4].offset).toBeCloseTo((1 - domainRight) * plotWidth, 6);
  });

  // The table above re-derives the pixel conversion, so it can only catch a
  // changed fraction, never a changed formula. These literals pin the formula.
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

  // A single axis has no gutter: its domain is the full width. What is left is
  // the reserve, on both sides, because the formula is symmetric -- the right
  // one is spare room rather than space any name needs.
  it('leaves no right gutter beyond the name reserve for a single axis', () => {
    expect(axisLayout(1200, [1]).gridRight).toBe(AXIS_NAME_ROOM_PX);
  });

  // The legacy helpers returned None here; the port has to hand ECharts a grid.
  it('falls back to the full width when no axis is in use', () => {
    expect(axisLayout(1200, []).gridRight).toBe(AXIS_NAME_ROOM_PX);
  });

  // ECharts computes its grid width as `container - left - right` and does not
  // clamp it, so two fixed reserves would invert the plot on a narrow chart.
  it.each([40, 50, 100, 240, 1200])('keeps the grid margins inside a %ipx container', (width) => {
    const layout = axisLayout(width, [1, 2, 3, 4]);

    expect(layout.gridLeft + layout.gridRight).toBeLessThan(width);
    expect(layout.positions[4].offset).toBeGreaterThanOrEqual(0);
  });
});

describe('groupVariablesByUnit', () => {
  it('keys each unit once, in first-seen order', () => {
    expect([...groupVariablesByUnit(fourUnitRun.variables).keys()]).toEqual([
      '%',
      'pH',
      'AU',
      '°C',
    ]);
  });

  it('collects every variable that shares a unit', () => {
    const groups = groupVariablesByUnit(singleUnitRun.variables);

    expect(groups.size).toBe(1);
    expect(groups.get('%')?.map((variable) => variable.variable_name)).toEqual(['DO', 'CO2']);
  });

  it('keys a missing unit as the em dash placeholder', () => {
    expect([...groupVariablesByUnit(sixUnitRun.variables).keys()]).toContain('—');
  });
});

describe('defaultAxisAssignment', () => {
  it('gives each unit its own axis, numbered in first-seen order', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);

    expect(layout.axes.map((axis) => axis.id)).toEqual([1, 2, 3, 4]);
    expect(layout.axes.map((axis) => axis.unit)).toEqual(['%', 'pH', 'AU', '°C']);
    expect(layout.axes.every((axis) => axis.mixed === undefined)).toBe(true);
    expect(layout.hidden).toEqual([]);
  });

  it('puts every variable sharing a unit on one axis', () => {
    const layout = defaultAxisAssignment(singleUnitRun.variables);

    expect(layout.axes).toHaveLength(1);
    expect(layout.axes[0].variables).toEqual(['DO', 'CO2']);
  });

  it('folds units past the fourth into axis 4 and flags it mixed', () => {
    const layout = defaultAxisAssignment(sixUnitRun.variables);

    expect(layout.axes).toHaveLength(4);
    expect(layout.axes[3].variables).toEqual(['TEMP', 'GLC', 'AGITATION']);
    expect(layout.axes[3].mixed).toBe(true);
    expect(layout.axes.slice(0, 3).every((axis) => axis.mixed === undefined)).toBe(true);
  });

  it('produces layouts the persisted schema accepts', () => {
    for (const run of [fourUnitRun, singleUnitRun, sixUnitRun]) {
      expect(() => PlotLayoutSchema.parse(defaultAxisAssignment(run.variables))).not.toThrow();
    }
  });

  it('assigns no axes to a run with no variables', () => {
    expect(defaultAxisAssignment([])).toEqual({ axes: [], hidden: [] });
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

  // ECharts throws on an empty `yAxis`, so this is the one case that keeps an
  // axis nothing is drawn on.
  it('keeps the stored axes when every variable is hidden', () => {
    const layout = defaultAxisAssignment(fourUnitRun.variables);
    const hidden = fourUnitRun.variables.map((variable) => variable.variable_name);

    expect(drawnAxes({ ...layout, hidden })).toEqual(layout.axes);
  });
});

describe('seriesColorFor', () => {
  // The option builder colours its series through this same helper, so a swatch
  // drawn from it matches the curve by construction.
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

// The positive case is covered above via defaultAxisAssignment; these are the
// constraints the schema exists to enforce where `usePlotLayout` parses a
// stored layout.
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
