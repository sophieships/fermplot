import { describe, expect, it } from 'vitest';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '../chart-rules';

describe('chart rules', () => {
  it('never smooths a series and never bridges a null', () => {
    expect(baseSeries()).toEqual({ smooth: false, connectNulls: false });
  });

  it('never animates a chart', () => {
    expect(CHART_ANIMATION).toBe(false);
  });

  // `scale: true` is what stops ECharts anchoring a value axis at zero, which
  // is the setting rule 2 -- never clip, never flatten -- comes down to.
  it('scales every value axis to its data', () => {
    expect(baseValueAxis()).toEqual({ type: 'value', scale: true });
  });

  // Spread into an option, so a fresh object per call: two axes sharing one
  // would share whatever a builder assigned onto the first.
  it('hands out a new object each call', () => {
    expect(baseValueAxis()).not.toBe(baseValueAxis());
    expect(baseSeries()).not.toBe(baseSeries());
  });
});
