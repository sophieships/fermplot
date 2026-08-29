import { describe, expect, it } from 'vitest';
import { dataZoomWindow } from '../chart-window';

describe('dataZoomWindow', () => {
  it('prefers exact value bounds', () => {
    expect(dataZoomWindow({ startValue: 12, endValue: 24 }, [0, 48])).toEqual([12, 24]);
  });

  it('derives bounds from percentages when ECharts omits values', () => {
    expect(dataZoomWindow({ start: 25, end: 75 }, [8, 24])).toEqual([12, 20]);
  });

  it('returns null for the full domain and malformed generations', () => {
    expect(dataZoomWindow({ batch: [{ start: 0, end: 100 }] }, [0, 48])).toBeNull();
    expect(dataZoomWindow({ startValue: 20, endValue: 10 }, [0, 48])).toBeNull();
  });
});
