import { describe, expect, it } from 'vitest';
import {
  formatDuration,
  formatRunDate,
  formatRunTimestamp,
  NO_TIMESTAMP,
  runTimestampTitle,
} from '@/features/runs/lib/run-utils';

describe('formatDuration', () => {
  it('says nothing when the server could not derive one', () => {
    // Start Time and End Time are honestly empty for a run ingested from elapsed hours;
    // an invented "0 h" would be worse than the dash.
    expect(formatDuration(undefined)).toBe('--');
    expect(formatDuration(Number.NaN)).toBe('--');
    expect(formatDuration(Number.POSITIVE_INFINITY)).toBe('--');
  });

  it('keeps a short run readable to two decimals', () => {
    expect(formatDuration(0.25)).toBe('0.25 h');
  });

  it('reports a sub-day run in hours', () => {
    expect(formatDuration(12)).toBe('12.0 h');
    expect(formatDuration(1)).toBe('1.0 h');
    expect(formatDuration(23.4)).toBe('23.4 h');
  });

  it('measures every run past a day in days and hours', () => {
    // #538: `36.0 h` used to sit beside `3 d 12 h` in the same column.
    expect(formatDuration(24)).toBe('1 d');
    expect(formatDuration(36.48)).toBe('1 d 12 h');
    expect(formatDuration(48)).toBe('2 d');
    expect(formatDuration(52.4)).toBe('2 d 4 h');
    expect(formatDuration(84)).toBe('3 d 12 h');
  });

  it('carries a rounded-up remainder into the day count', () => {
    // 47.6 h is 1 d and 23.6 h, which rounds to a whole second day rather than `1 d 24 h`.
    expect(formatDuration(47.6)).toBe('2 d');
  });
});

// One formatter, so the runs table and the run header cannot print the same instant as
// two different times (#559) — the table used to render UTC while detail rendered the
// reader's clock. The zone is pinned here because a test machine's zone is not a fact
// about the product.
describe('run timestamp formatters', () => {
  const INSTANT = '2025-02-19T12:00:00Z';

  it('prints a date alone for the list column', () => {
    expect(formatRunDate(INSTANT)).toBe('19 Feb 2025');
  });

  it('prints day, month, year, minutes and a zone for detail surfaces', () => {
    // `d MMM yyyy, HH:mm ZZZ`: no seconds, no month-first order, and never without a zone.
    expect(formatRunTimestamp(INSTANT)).toMatch(/^19 Feb 2025, \d{2}:\d{2} .+$/);
    expect(formatRunTimestamp(INSTANT)).not.toMatch(/:\d{2}:\d{2}/);
  });

  it('hands the exact instant to the title attribute, offset included', () => {
    expect(runTimestampTitle(INSTANT)).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
  });

  it.each([undefined, null, '', 'not-a-date'])('leaves %s as the tables dash', (value) => {
    expect(formatRunDate(value)).toBe(NO_TIMESTAMP);
    expect(formatRunTimestamp(value)).toBe(NO_TIMESTAMP);
    expect(runTimestampTitle(value)).toBeUndefined();
  });

  it('accepts a Date as well as a wire string, so the table need not re-serialise', () => {
    expect(formatRunDate(new Date(INSTANT))).toBe(formatRunDate(INSTANT));
  });
});
