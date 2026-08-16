import { describe, expect, it } from 'vitest';
import {
  STATS_WINDOW_DAYS,
  USAGE_WINDOW_DAYS,
  utcDayKeys,
  windowStart,
} from '../use-dashboard-data';

describe('utcDayKeys', () => {
  it('ends on the day of `now` and runs oldest first', () => {
    expect(utcDayKeys(new Date('2026-08-16T23:59:59Z'), 3)).toEqual([
      '2026-08-14',
      '2026-08-15',
      '2026-08-16',
    ]);
  });

  it('returns one key per requested day', () => {
    const now = new Date('2026-08-16T12:00:00Z');

    expect(utcDayKeys(now, STATS_WINDOW_DAYS)).toHaveLength(STATS_WINDOW_DAYS);
    expect(utcDayKeys(now, USAGE_WINDOW_DAYS)).toHaveLength(USAGE_WINDOW_DAYS);
  });

  it('walks back across month and year boundaries', () => {
    expect(utcDayKeys(new Date('2026-03-02T00:00:00Z'), 3)).toEqual([
      '2026-02-28',
      '2026-03-01',
      '2026-03-02',
    ]);
    expect(utcDayKeys(new Date('2027-01-01T06:00:00Z'), 2)).toEqual(['2026-12-31', '2027-01-01']);
  });

  it('is unchanged by the time of day, so the query key survives a re-render', () => {
    expect(utcDayKeys(new Date('2026-08-16T00:00:01Z'), 5)).toEqual(
      utcDayKeys(new Date('2026-08-16T23:59:58Z'), 5)
    );
  });
});

describe('windowStart', () => {
  it('starts at midnight UTC on the oldest day of the window', () => {
    expect(windowStart(utcDayKeys(new Date('2026-08-16T18:00:00Z'), 7))).toBe(
      '2026-08-10T00:00:00Z'
    );
  });
});
