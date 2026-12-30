import { describe, expect, it } from 'vitest';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import { PlotLayoutSchema } from '@/lib/validation/plot-layout.schema';
import {
  AXIS_NAME_ROOM_PX,
  axisLayout,
  axisTitle,
  showMarkers,
  UNMEASURED_WIDTH_PX,
} from '../run-time-series-layout';

describe('axisLayout', () => {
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

  it.each([[358, [1] as AxisId[]]])(
    'reserves no axis-name room on the right at %s px when nothing is drawn there',
    (width, usedAxes) => {
      const layout = axisLayout(width, usedAxes);

      expect(layout.gridLeft).toBe(AXIS_NAME_ROOM_PX);
      expect(layout.gridRight).toBe(16);
    }
  );

  it('leaves most of the assumed width to the plot before the chart is measured', () => {
    const layout = axisLayout(null, [1, 2, 3, 4]);

    expect(layout.gridLeft).toBe(AXIS_NAME_ROOM_PX);
    expect(layout.gridLeft + layout.gridRight).toBeLessThan(UNMEASURED_WIDTH_PX / 2);
  });

  it.each([40])('keeps the grid margins inside a %ipx container', (width) => {
    const layout = axisLayout(width, [1, 2, 3, 4]);

    expect(layout.gridLeft + layout.gridRight).toBeLessThan(width);
    expect(layout.positions[4].offset).toBeGreaterThanOrEqual(0);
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
});
