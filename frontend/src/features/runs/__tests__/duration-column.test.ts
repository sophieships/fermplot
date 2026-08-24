import { describe, expect, it } from 'vitest';
import { formatDuration } from '../components/runs-table';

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

  it('reports a fermentation-length run in hours', () => {
    expect(formatDuration(36.48)).toBe('36.5 h');
    expect(formatDuration(1)).toBe('1.0 h');
  });

  it('switches to days once hours stop being legible', () => {
    expect(formatDuration(48)).toBe('2 d');
    expect(formatDuration(52.4)).toBe('2 d 4 h');
  });
});
