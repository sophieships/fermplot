import { describe, expect, it } from 'vitest';
import { clockLabel } from '@/components/charts/metric-panel-option';
import {
  alignmentAxisMode,
  alignmentRequestFields,
  alignmentWindowLabel,
  parseCompareAlignment,
  returnedSeriesFrame,
  seriesFrameAxisNote,
} from '../lib/compare-alignment';
import { bandsInDomain, cohortEventBands, runsMissingAnchor } from '../lib/compare-events';
import type { RunComparisonSeries } from '@/lib/validation/runs.schema';

const RUN_A = 'run-a';
const RUN_B = 'run-b';

const ORIGIN = Date.UTC(2026, 7, 18, 0, 0, 0);
const at = (hours: number) => new Date(ORIGIN + hours * 3_600_000).toISOString();

describe('alignmentRequestFields', () => {
  it('asks for relative time anchored on the named event', () => {
    expect(alignmentRequestFields('inoculation')).toEqual({
      alignment: 'relative',
      event_anchor: 'inoculation',
    });
    expect(alignmentRequestFields('induction')).toEqual({
      alignment: 'relative',
      event_anchor: 'induction',
    });
  });

  it('asks for absolute time, and no anchor, for clock time', () => {
    expect(alignmentRequestFields('clock')).toEqual({ alignment: 'absolute' });
  });

  it('reads clock time as a wall-clock axis and the rest as elapsed hours', () => {
    expect(alignmentAxisMode('clock')).toBe('clock');
    expect(alignmentAxisMode('induction')).toBe('relative');
  });
});

describe('parseCompareAlignment', () => {
  it('defaults to inoculation, which is where a fermentation starts', () => {
    expect(parseCompareAlignment(null)).toBe('inoculation');
    expect(parseCompareAlignment('nonsense')).toBe('inoculation');
  });

  it('reads the pre-redesign values as the alignment they meant', () => {
    expect(parseCompareAlignment('relative')).toBe('inoculation');
    expect(parseCompareAlignment('absolute')).toBe('clock');
  });
});

describe('cohortEventBands', () => {
  const events = (offsets: Record<string, number>) =>
    Object.entries(offsets).map(([event_type, hours]) => ({
      id: `${event_type}-${hours}`,
      event_type,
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
      { label: 'Induction', from: 8, to: 14 },
      { label: 'Harvest', from: 40, to: 44 },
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

    expect(bands).toEqual([{ label: 'Induction', from: 0, to: 0 }]);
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

describe('runsMissingAnchor', () => {
  it('reads the runs the server said it could not anchor', () => {
    const missing = runsMissingAnchor([
      { code: 'missing_anchor', detail: { run_id: RUN_A } },
      { code: 'series_downsampled', detail: { run_id: RUN_B } },
    ]);

    expect([...missing]).toEqual([RUN_A]);
  });
});

describe('alignmentWindowLabel', () => {
  it('reads an aligned window as the duration it is', () => {
    expect(alignmentWindowLabel('inoculation', [0, 48.4])).toBe('0–48 h');
    expect(alignmentWindowLabel('induction', [-12, 36])).toBe('-12–36 h');
  });

  it('reads a clock window as two dates, never as epoch hours', () => {
    const start = Date.UTC(2026, 7, 18, 0, 0, 0) / 3_600_000;
    const label = alignmentWindowLabel('clock', [start, start + 48]);

    expect(label).not.toMatch(/h$/);
    expect(label).not.toMatch(/49\d{4}/);
    expect(label).toBe(`${clockLabel(start, 0)} – ${clockLabel(start + 48, 0)}`);
  });
});

describe('returnedSeriesFrame', () => {
  const series = (frame: string, anchor: string | null) =>
    ({ frame, anchor_event_type: anchor }) as unknown as RunComparisonSeries;

  it('reads the one frame every returned series is in', () => {
    expect(
      returnedSeriesFrame([series('anchor_relative', 'induction'), series('anchor_relative', 'induction')])
    ).toEqual({ frame: 'anchor_relative', anchor_event_type: 'induction' });
  });

  it('names no frame when none came back or the series disagree', () => {
    expect(returnedSeriesFrame([])).toBeNull();
    expect(returnedSeriesFrame([series('anchor_relative', 'induction'), series('absolute', null)])).toBeNull();
  });
});

describe('seriesFrameAxisNote', () => {
  it('names the anchor the returned series is measured from', () => {
    expect(
      seriesFrameAxisNote({ frame: 'anchor_relative', anchor_event_type: 'induction' }, 'inoculation')
    ).toBe('elapsed hours from each run’s own induction');
  });

  it('falls back to the control when no series came back', () => {
    expect(seriesFrameAxisNote(null, 'clock')).toBe(
      'wall-clock time, so each run sits where it happened'
    );
  });
});
