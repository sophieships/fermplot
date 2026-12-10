import * as echarts from 'echarts/core';
import { describe, expect, it } from 'vitest';
import { platformApi } from 'zrender/lib/core/platform.js';
import {
  axisOriginLabel,
  layoutEventLabels,
  mergeCoincidentMarkers,
  PANEL_RIGHT_PX,
  PANEL_Y_GUTTER_PX,
  type PlacedEventLabel,
} from '../event-label-placement';
import { TEST_CHART_THEME } from './fixtures/chart-theme';

const FONT = TEST_CHART_THEME.sans;
const PLOT = { left: 54, right: 305 };

function place(rules: { rulePx: number; text: string }[], plot = PLOT) {
  return layoutEventLabels(
    rules,
    rules.map(({ rulePx }) => rulePx),
    plot,
    FONT
  );
}

function expectApart(placed: readonly PlacedEventLabel[]) {
  const sorted = [...placed].sort((left, right) => left.left - right.left);
  for (let i = 1; i < sorted.length; i += 1) {
    expect(sorted[i].left).toBeGreaterThanOrEqual(sorted[i - 1].right);
  }
}

describe('layoutEventLabels', () => {
  it.each([
    [60, 'right'],
    [200, 'right'],
    [242, 'right'],
    [245, 'left'],
    [305, 'left'],
  ])('puts the label of a rule at %ipx on its %s', (rulePx, side) => {
    expect(place([{ rulePx, text: 'Event' }])[0].side).toBe(side);
  });

  it('puts a label on the left of its rule when the right would run past the plot', () => {
    const [placed] = place([{ rulePx: 230, text: 'Temperature shift' }]);

    expect(placed.side).toBe('left');
    expect(placed.left).toBeGreaterThanOrEqual(PLOT.left);
  });

  it('keeps a label off the gutter when the plot has collapsed to a point', () => {
    const [placed] = place([{ rulePx: 54, text: 'Event' }], { left: 54, right: 54 });

    expect(placed).toBeUndefined();
  });

  it('measures a label in the font it is drawn in', () => {
    const measureText = platformApi.measureText;
    echarts.setPlatformAPI({
      measureText: (text: string, font?: string) =>
        font?.includes('Wide Sans')
          ? ({ width: 11 * text.length } as TextMetrics)
          : measureText(text, font),
    });
    try {
      const [placed] = layoutEventLabels(
        [{ rulePx: 100, text: 'Feed start' }],
        [100],
        PLOT,
        "'Wide Sans', sans-serif"
      );

      expect(placed.right - placed.left).toBe(110);
    } finally {
      echarts.setPlatformAPI({ measureText });
    }
  });

  it('never slides a label past the next rule, so no leader crosses one', () => {
    const placed = layoutEventLabels(
      [
        { rulePx: 60, text: 'Feed start' },
        { rulePx: 66, text: 'Induction' },
      ],
      [60, 66, 72],
      PLOT,
      FONT
    );

    expect(placed.map(({ text }) => text)).toEqual(['Feed start']);
  });

  it('lets a leader pass under the end of the label before it', () => {
    const placed = place([
      { rulePx: 64.5, text: 'Feed start' },
      { rulePx: 101, text: 'Induction' },
    ]);

    expect(placed.map(({ text, leader }) => [text, leader])).toEqual([
      ['Feed start', false],
      ['Induction', true],
    ]);
    expectApart(placed);
  });

  it('turns a label to the other side of its rule to make room for a lower-ranked one', () => {
    const placed = layoutEventLabels(
      [
        { rulePx: 150, text: 'Feed start', rank: 1 },
        { rulePx: 160, text: 'Media change', rank: 3 },
      ],
      [150, 160],
      PLOT,
      FONT
    );

    expect(placed.map(({ text, side, leader }) => [text, side, leader])).toEqual([
      ['Feed start', 'left', false],
      ['Media change', 'right', false],
    ]);
  });

  it('slides a label for one of the same rank, but never for a lower rank', () => {
    const requests = (rank: number) => [
      { rulePx: 60, text: 'Feed start', rank: 1 },
      { rulePx: 56, text: 'pH', rank },
    ];
    const same = layoutEventLabels(requests(1), [56, 60], PLOT, FONT);
    const lower = layoutEventLabels(requests(3), [56, 60], PLOT, FONT);

    expect(same.map(({ text, leader }) => [text, leader])).toEqual([
      ['pH', false],
      ['Feed start', true],
    ]);
    expect(lower.map(({ text, left }) => [text, left])).toEqual([['Feed start', 63]]);
  });

  it('leaves a label out when no arrangement fits it', () => {
    const placed = place(
      ['Feed start', 'Base addition', 'Temperature shift', 'Antifoam', 'Sample'].map((text, i) => ({
        rulePx: 170 + i * 2.6,
        text,
      }))
    );

    expect(placed.length).toBeGreaterThan(0);
    expect(placed.length).toBeLessThan(5);
    expectApart(placed);
  });

  it('fits all four labels in a 313px run panel', () => {
    const plot = { left: PANEL_Y_GUTTER_PX, right: 313 - PANEL_RIGHT_PX };
    const events = [
      { hours: 82, text: 'Harvest', width: 37 },
      { hours: 97, text: 'Feed start', width: 35 },
      { hours: 119, text: 'Addition', width: 45 },
      { hours: 237, text: 'Transfer', width: 44 },
    ];
    const requests = events.map(({ hours, text }) => ({ rulePx: plot.left + hours, text }));
    const measureText = platformApi.measureText;
    // Feed start must be narrow enough for Harvest's leader to pass under its end.
    echarts.setPlatformAPI({
      measureText: (text: string, font?: string) => {
        const event = events.find((event) => event.text === text);
        return font?.includes('Narrow Sans') && event
          ? ({ width: event.width } as TextMetrics)
          : measureText(text, font);
      },
    });
    try {
      const placed = layoutEventLabels(
        requests,
        requests.map(({ rulePx }) => rulePx),
        plot,
        "'Narrow Sans', sans-serif"
      );

      expect(placed.map(({ text, side, left, leader }) => [text, side, left, leader])).toEqual([
        ['Harvest', 'left', 70, true],
        ['Feed start', 'left', 113, false],
        ['Addition', 'right', 176, false],
        ['Transfer', 'left', 244, false],
      ]);
    } finally {
      echarts.setPlatformAPI({ measureText });
    }
  });

  it('lays out 200 event times without a search blow-up', () => {
    const plot = { left: 0, right: 1500 };
    const requests = Array.from({ length: 200 }, (_, index) => ({
      rulePx: 7.5 * index,
      text: ['Feed start', 'Addition', 'Transfer', 'Harvest'][index % 4],
    }));
    const rules = requests.map(({ rulePx }) => rulePx);
    const runs = 20;
    layoutEventLabels(requests, rules, plot, FONT);
    const started = performance.now();
    for (let run = 0; run < runs; run += 1) layoutEventLabels(requests, rules, plot, FONT);
    const average = (performance.now() - started) / runs;

    // CI runs DOM tests up to 13x slower than a laptop (5.6 ms here). The bound catches a search
    // that grows exponentially, which takes seconds, not a slow frame.
    expect(average, `average layout time: ${average.toFixed(2)} ms`).toBeLessThan(250);
  });
});

describe('mergeCoincidentMarkers', () => {
  it('names the events of one hour in one label, in time order', () => {
    expect(
      mergeCoincidentMarkers([
        { hours: 48, label: 'Harvest' },
        { hours: 8.5, label: 'Feed start' },
        { hours: 8.5, label: 'Production start' },
        { hours: 8.5, label: 'Feed start' },
      ])
    ).toEqual([
      { hours: 8.5, label: 'Feed start · Production start' },
      { hours: 48, label: 'Harvest' },
    ]);
  });

  it('ranks a merged label as its highest-ranked event', () => {
    expect(
      mergeCoincidentMarkers([
        { hours: 0, label: 'Inoculation', kind: 'inoculation' },
        { hours: 0, label: 'Transfer', kind: 'transfer' },
      ])
    ).toEqual([{ hours: 0, label: 'Inoculation · Transfer', kind: 'transfer' }]);
  });
});

describe('axisOriginLabel', () => {
  it.each([
    ['one event at hour 0', [{ hours: 0, label: 'Inoculation' }], 'Inoculation'],
    [
      'the same event twice at hour 0',
      [0, 0].map((hours) => ({ hours, label: 'Inoculation' })),
      'Inoculation',
    ],
    [
      'two events at hour 0',
      [
        { hours: 0, label: 'Inoculation' },
        { hours: 0, label: 'Feed start' },
      ],
      null,
    ],
    ['no event at hour 0', [{ hours: 0.01, label: 'Inoculation' }], null],
    [
      'an incident beside the event at hour 0',
      [
        { hours: 0, label: 'Inoculation', kind: 'inoculation' },
        { hours: 0, label: 'Probe calibration', kind: 'probe_calibration' },
      ],
      'Inoculation',
    ],
  ])('reads %s', (_name, markers, expected) => {
    expect(axisOriginLabel(markers)).toBe(expected);
  });
});

// Event times from the demo corpus: inoculation at 0 h, feed start, the production
// milestone, and harvest at the end of the run.
const DEMO_RUNS: [string, number, string, number, number][] = [
  ['E. coli BL21(DE3)', 6.7, 'Induction', 14.0, 48],
  ['E. coli K-12', 5.6, 'Induction', 12.9, 36],
  ['CHO-K1', 69.4, 'Temperature shift', 144, 336],
  ['CHO-DG44', 70.2, 'Temperature shift', 144, 312],
  ['Komagataella phaffii', 11.8, 'Induction', 45.3, 120],
  ['Pichia pastoris MutS', 14.2, 'Induction', 49.7, 132],
  ['S. cerevisiae (48 h)', 8.5, 'Production start', 8.5, 48],
  ['S. cerevisiae (60 h)', 10.2, 'Production start', 10.2, 60],
  ['Bacillus subtilis', 10.5, 'Production start', 21.5, 72],
  ['Bacillus licheniformis', 11.3, 'Production start', 21.0, 84],
  ['Penicillium chrysogenum', 30.0, 'Production start', 70.3, 220],
  ['Penicillium rubens', 27.9, 'Production start', 67.4, 196],
];

// From the narrowest panel the run and Compare grids lay out to a wide single column.
const PANEL_WIDTHS = Array.from({ length: 55 }, (_, i) => 320 + i * 20);

describe('the demo corpus on one line', () => {
  it.each(DEMO_RUNS)(
    '%s: every milestone is named in full at every panel width',
    (_organism, feed, milestone, milestoneAt, harvest) => {
      const markers = mergeCoincidentMarkers([
        { hours: feed, label: 'Feed start' },
        { hours: milestoneAt, label: milestone },
        { hours: harvest, label: 'Harvest' },
      ]);
      for (const width of PANEL_WIDTHS) {
        const plot = { left: PANEL_Y_GUTTER_PX, right: width - PANEL_RIGHT_PX };
        const toPx = (hours: number) => plot.left + ((plot.right - plot.left) * hours) / harvest;
        const rules = [0, ...markers.map((marker) => marker.hours)].map(toPx);
        const placed = layoutEventLabels(
          markers.map((marker) => ({ rulePx: toPx(marker.hours), text: marker.label })),
          rules,
          plot,
          FONT
        );

        expect({ width, labels: placed.map(({ text }) => text) }).toEqual({
          width,
          labels: markers.map(({ label }) => label),
        });
        expectApart(placed);
        for (const label of placed) {
          expect(label.left).toBeGreaterThanOrEqual(plot.left);
          expect(label.right).toBeLessThanOrEqual(plot.right);
          if (!label.leader) continue;
          const [from, to] =
            label.side === 'right' ? [label.rulePx, label.left] : [label.right, label.rulePx];
          expect(rules.filter((px) => px > from && px < to)).toEqual([]);
        }
      }
    }
  );
});
