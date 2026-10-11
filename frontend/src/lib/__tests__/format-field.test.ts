import { describe, expect, it } from 'vitest';
import { formatFieldValue } from '../format-field';
import { formatTimestamp } from '../format-timestamp';
import { humanizeCode } from '../status';

describe('humanizeCode', () => {
  it.each([
    ['vessel_id', 'Vessel ID'],
    ['feed_start', 'Feed start'],
    ['ph_setpoint', 'pH setpoint'],
    ['source_run_ids', 'Source run IDs'],
    ['__', ''],
  ])('reads %p as %p', (code, expected) => {
    expect(humanizeCode(code)).toBe(expected);
  });
});

describe('formatFieldValue', () => {
  it.each([
    [null, '--'],
    ['', '--'],
    [true, 'Yes'],
    [false, 'No'],
    [12000, '12,000'],
    [0.1234567, '0.1235'],
    ['E. coli', 'E. coli'],
    [[1, 2], '1, 2'],
  ])('formats %p as %p', (value, expected) => {
    expect(formatFieldValue(value)).toBe(expected);
  });

  it('formats an ISO timestamp as a date and time', () => {
    const value = '2025-02-19T20:00:00Z';
    expect(formatFieldValue(value)).toBe(formatTimestamp(value));
  });

  it('labels the fields of an object', () => {
    expect(formatFieldValue({ source_kind: 'manual', row_count: 3 })).toBe(
      'Source kind: manual · Row count: 3'
    );
  });
});
