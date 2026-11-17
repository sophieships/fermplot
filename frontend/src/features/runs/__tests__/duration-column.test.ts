import { describe, expect, it } from 'vitest';
import { formatDuration } from '@/features/runs/lib/run-utils';
import {
  formatDate,
  formatTimestamp,
  NO_TIMESTAMP,
  timestampTitle,
} from '@/lib/format-timestamp';

describe('formatDuration', () => {
  it('says nothing when the server could not derive one', () => {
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

  it('reports a run under three days in whole hours', () => {
    expect(formatDuration(24)).toBe('24 h');
    expect(formatDuration(36.48)).toBe('36 h');
    expect(formatDuration(48)).toBe('48 h');
    expect(formatDuration(71.4)).toBe('71 h');
  });

  it('measures every run from three days in days and hours', () => {
    expect(formatDuration(72)).toBe('3 d');
    expect(formatDuration(84)).toBe('3 d 12 h');
    expect(formatDuration(100.4)).toBe('4 d 4 h');
  });

  it('carries a rounded-up remainder into the day count', () => {
    expect(formatDuration(95.6)).toBe('4 d');
  });
});

describe('run timestamp formatters', () => {
  const INSTANT = '2025-02-19T12:00:00Z';

  it('prints a date alone for the list column', () => {
    expect(formatDate(INSTANT)).toBe('19 Feb 2025');
  });

  it('abbreviates September to three letters like every other month', () => {
    expect(formatDate('2026-09-29T12:00:00Z')).toBe('29 Sep 2026');
  });

  it('prints day, month, year, minutes and a zone for detail surfaces', () => {
    expect(formatTimestamp(INSTANT)).toMatch(/^19 Feb 2025, \d{2}:\d{2} .+$/);
    expect(formatTimestamp(INSTANT)).not.toMatch(/:\d{2}:\d{2}/);
  });

  it('hands the exact instant to the title attribute, offset included', () => {
    expect(timestampTitle(INSTANT)).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
  });

  it.each([undefined, null, '', 'not-a-date'])('leaves %s as the tables dash', (value) => {
    expect(formatDate(value)).toBe(NO_TIMESTAMP);
    expect(formatTimestamp(value)).toBe(NO_TIMESTAMP);
    expect(timestampTitle(value)).toBeUndefined();
  });

  it('accepts a Date as well as a wire string, so the table need not re-serialise', () => {
    expect(formatDate(new Date(INSTANT))).toBe(formatDate(INSTANT));
  });
});
