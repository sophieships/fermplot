import { describe, expect, it } from 'vitest';
import { clockLabel } from '@/components/charts/metric-panel-option';
import {
  alignmentAxisMode,
  alignmentRequestFields,
  alignmentWindowLabel,
  parseCompareAlignment,
} from '../lib/compare-alignment';
import { bandsInDomain, bandsNarrowerThanHalf, cohortEventBands } from '../lib/compare-events';

const RUN_A = 'run-a';
const RUN_B = 'run-b';

const ORIGIN = Date.UTC(2026, 7, 18, 0, 0, 0);
const at = (hours: number) => new Date(ORIGIN + hours * 3_600_000).toISOString();

describe('alignmentRequestFields', () => {
  it('asks for relative time anchored on the named event', () => {
    expect(alignmentRequestFields('inoculation')).toEqual({
      alignment: 'relative',
      event_anchor_kind: 'inoculation',
    });
    expect(alignmentRequestFields('induction')).toEqual({
      alignment: 'relative',
      event_anchor_kind: 'induction',
    });
  });

  it('asks for absolute time, and no anchor, for clock time', () => {
    expect(alignmentRequestFields('clock')).toEqual({ alignment: 'absolute' });
  });

  it('asks for relative time with no anchor for elapsed time from each run’s start', () => {
    expect(alignmentRequestFields('elapsed')).toEqual({
      alignment: 'relative',
      event_anchor_kind: null,
    });
  });

  it('reads clock time as a wall-clock axis and the rest as elapsed hours', () => {
    expect(alignmentAxisMode('clock')).toBe('clock');
    expect(alignmentAxisMode('induction')).toBe('relative');
    expect(alignmentAxisMode('elapsed')).toBe('relative');
  });
});

describe('parseCompareAlignment', () => {
  it('lets the server choose the anchor by default', () => {
    expect(alignmentRequestFields(parseCompareAlignment(null))).toEqual({ alignment: 'relative' });
  });

  it('reads the pre-redesign values as the alignment they meant', () => {
    expect(parseCompareAlignment('relative')).toBe('elapsed');
    expect(parseCompareAlignment('absolute')).toBe('clock');
  });

  it('reads every alignment it writes', () => {
    expect(parseCompareAlignment('elapsed')).toBe('elapsed');
  });
});

describe('cohortEventBands', () => {
  const events = (offsets: Record<string, number>) =>
    Object.entries(offsets).map(([event_type, hours]) => ({
      id: `${event_type}-${hours}`,
      event_type,
      event_kind: event_type,
      event_ts_utc: at(hours),
      time_source: 'synthetic',
      description: null,
      created_at: at(0),
      created_by: 'test',
    }));

  it('spans the cohort’s earliest and latest, one band per event type', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ induction: 8, harvest: 40 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ induction: 14, harvest: 44 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Induction', from: 8, to: 14, kind: 'induction', everyRun: true },
      { label: 'Harvest', from: 40, to: 44, kind: 'harvest', everyRun: true },
    ]);
  });

  it('marks an incident where it happened in each run instead of spanning the cohort', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ antifoam_addition: 10 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ antifoam_addition: 30 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Antifoam addition', from: 10, to: 10, kind: 'antifoam_addition', everyRun: false },
      { label: 'Antifoam addition', from: 30, to: 30, kind: 'antifoam_addition', everyRun: false },
    ]);
  });

  it('marks a contamination where it happened in each run instead of spanning the cohort', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ contamination_detected: 30 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ contamination_detected: 90 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      {
        label: 'Contamination detected',
        from: 30,
        to: 30,
        kind: 'contamination_detected',
        everyRun: false,
      },
      {
        label: 'Contamination detected',
        from: 90,
        to: 90,
        kind: 'contamination_detected',
        everyRun: false,
      },
    ]);
  });

  it('marks an incident two runs share at one hour once, as first spelled', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ foam_out: 3 }) },
        {
          runId: RUN_B,
          originMs: ORIGIN,
          events: events({ Foam_Out: 3 }).map((event) => ({ ...event, event_kind: 'foam_out' })),
        },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Foam out', from: 3, to: 3, kind: 'foam_out', everyRun: true },
    ]);
  });

  it('keeps an incident apart from a source label that names it with its hour', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ foam_out: 3 }) },
        {
          runId: RUN_B,
          originMs: ORIGIN,
          events: events({ 'foam_out@3': 8 }).map((event) => ({
            ...event,
            event_kind: 'unassigned',
          })),
        },
      ],
      'relative'
    );

    expect(bands.map(({ from, to, kind }) => [from, to, kind])).toEqual([
      [3, 3, 'foam_out'],
      [8, 8, 'unassigned'],
    ]);
  });

  it('marks an event the catalogue does not know where it happened in each run', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ do_cascade_on: 5 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ do_cascade_on: 9 }) },
      ].map((run) => ({
        ...run,
        events: run.events.map((event) => ({ ...event, event_kind: 'unassigned' })),
      })),
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Do cascade on', from: 5, to: 5, kind: 'unassigned', everyRun: false },
      { label: 'Do cascade on', from: 9, to: 9, kind: 'unassigned', everyRun: false },
    ]);
  });

  it('draws a type the runs declare as different kinds the same way in either run order', () => {
    const runs = [
      {
        runId: RUN_A,
        originMs: ORIGIN,
        events: events({ ' Checkpoint ': 8 }).map((event) => ({
          ...event,
          event_kind: 'foam_out',
        })),
      },
      {
        runId: RUN_B,
        originMs: ORIGIN,
        events: events({ checkpoint: 12 }).map((event) => ({ ...event, event_kind: 'transfer' })),
      },
    ];
    const drawn = (order: typeof runs) =>
      cohortEventBands(order, 'relative').map(({ from, kind }) => [from, kind]);

    expect(drawn(runs)).toEqual([
      [8, 'foam_out'],
      [12, 'transfer'],
    ]);
    expect(drawn([...runs].reverse())).toEqual(drawn(runs));
  });

  it('draws a contamination and an incident that share a name and an hour in either run order', () => {
    const alert = (kind: string) =>
      events({ Alert: 8 }).map((event) => ({ ...event, event_kind: kind }));
    const runs = [
      { runId: RUN_A, originMs: ORIGIN, events: alert('contamination_detected') },
      { runId: RUN_B, originMs: ORIGIN, events: alert('foam_out') },
    ];
    const drawn = (order: typeof runs) =>
      cohortEventBands(order, 'relative').map(({ from, kind }) => [from, kind]);

    expect(drawn(runs)).toEqual([
      [8, 'contamination_detected'],
      [8, 'foam_out'],
    ]);
    expect(drawn([...runs].reverse())).toEqual(drawn(runs));
  });

  it('leaves out the event each run is aligned to, whatever its name', () => {
    const anchor = (type: string) => [
      ...events({ [type]: 0 }).map((event) => ({ ...event, event_kind: 'unassigned' })),
      ...events({ transfer: 0 }),
    ];
    const bands = cohortEventBands(
      [
        {
          runId: RUN_A,
          originMs: ORIGIN,
          anchorEventId: 'media check-0',
          events: anchor('media check'),
        },
        {
          runId: RUN_B,
          originMs: ORIGIN,
          anchorEventId: 'checkpoint-0',
          events: anchor('checkpoint'),
        },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Transfer', from: 0, to: 0, kind: 'transfer', everyRun: true },
    ]);
  });

  it('counts a mark that every run has at one hour as every run’s', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ contamination_detected: 0 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ contamination_detected: 0 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      {
        label: 'Contamination detected',
        from: 0,
        to: 0,
        kind: 'contamination_detected',
        everyRun: true,
      },
    ]);
  });

  it('bands a type the catalogue knows in one run as that kind in every run', () => {
    const bands = cohortEventBands(
      [
        {
          runId: RUN_A,
          originMs: ORIGIN,
          events: events({ checkpoint: 5 }).map((event) => ({
            ...event,
            event_kind: 'unassigned',
          })),
        },
        {
          runId: RUN_B,
          originMs: ORIGIN,
          events: events({ checkpoint: 7 }).map((event) => ({ ...event, event_kind: 'transfer' })),
        },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Checkpoint', from: 5, to: 7, kind: 'transfer', everyRun: true },
    ]);
  });

  it('draws one band for event types that differ only in case, labelled as first spelled', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ Feed_Start: 8 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ feed_start: 14 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Feed Start', from: 8, to: 14, kind: 'Feed_Start', everyRun: true },
    ]);
  });

  it('collapses to a rule when the cohort agrees on the event', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN + 8 * 3_600_000, events: events({ induction: 8 }) },
        { runId: RUN_B, originMs: ORIGIN + 14 * 3_600_000, events: events({ induction: 14 }) },
      ],
      'relative'
    );

    expect(bands).toEqual([
      { label: 'Induction', from: 0, to: 0, kind: 'induction', everyRun: true },
    ]);
  });

  it('marks a band that some placed run does not record', () => {
    const bands = cohortEventBands(
      [
        { runId: RUN_A, originMs: ORIGIN, events: events({ inoculation: 0, induction: 8 }) },
        { runId: RUN_B, originMs: ORIGIN, events: events({ induction: 14 }) },
        { runId: 'run-c', originMs: null, events: events({ inoculation: 0 }) },
      ],
      'relative'
    );

    expect(bands.map(({ label, everyRun }) => [label, everyRun])).toEqual([
      ['Inoculation', false],
      ['Induction', true],
    ]);
  });

  it('gives a run with no origin no events at all, rather than events at a guess', () => {
    expect(
      cohortEventBands(
        [{ runId: RUN_A, originMs: null, events: events({ induction: 8 }) }],
        'relative'
      )
    ).toEqual([]);
  });

  it('places events on the wall clock in clock mode, where every run has an origin', () => {
    const [band] = cohortEventBands(
      [{ runId: RUN_A, originMs: null, events: events({ induction: 8 }) }],
      'clock'
    );

    expect(band.from).toBe((ORIGIN + 8 * 3_600_000) / 3_600_000);
  });
});

describe('bandsNarrowerThanHalf', () => {
  it('drops a band wider than half the axis and keeps the rest', () => {
    expect(
      bandsNarrowerThanHalf(
        [
          { label: 'Inoculation', from: 0, to: 70 },
          { label: 'Induction', from: 10, to: 60 },
          { label: 'Harvest', from: 90, to: 92 },
        ],
        [0, 100]
      )
    ).toEqual([
      { label: 'Induction', from: 10, to: 60 },
      { label: 'Harvest', from: 90, to: 92 },
    ]);
  });
});

describe('bandsInDomain', () => {
  it('drops a band the plotted axis does not reach', () => {
    const bands = [
      { label: 'Induction', from: 8, to: 14 },
      { label: 'Harvest', from: 400, to: 420 },
    ];

    expect(bandsInDomain(bands, [0, 48])).toEqual([bands[0]]);
  });

  it('has nothing to place when nothing is plotted', () => {
    expect(bandsInDomain([{ label: 'Induction', from: 8, to: 14 }], null)).toEqual([]);
  });
});

describe('alignmentWindowLabel', () => {
  it('reads an aligned window as the duration it is', () => {
    expect(alignmentWindowLabel('inoculation', [0, 48.4])).toBe('0–48 h');
    expect(alignmentWindowLabel('induction', [-12, 36])).toBe('-12–36 h');
    expect(alignmentWindowLabel('elapsed', [0, 72])).toBe('0–72 h');
  });

  it('reads a clock window as two dates, never as epoch hours', () => {
    const start = Date.UTC(2026, 7, 18, 0, 0, 0) / 3_600_000;
    const label = alignmentWindowLabel('clock', [start, start + 48]);

    expect(label).not.toMatch(/h$/);
    expect(label).not.toMatch(/49\d{4}/);
    expect(label).toBe(`${clockLabel(start, 0)} – ${clockLabel(start + 48, 0)}`);
  });
});
