import { describe, expect, it } from 'vitest';
import { baseSeries, baseValueAxis, CHART_ANIMATION } from '../chart-rules';

describe('chart rules', () => {
  it('never smooths a series and never bridges a null', () => {
    expect(baseSeries()).toEqual({ smooth: false, connectNulls: false });
  });

  it('never animates a chart', () => {
    expect(CHART_ANIMATION).toBe(false);
  });

  it('scales every value axis to its data', () => {
    expect(baseValueAxis()).toEqual({ type: 'value', scale: true });
  });

  it('hands out a new object each call', () => {
    expect(baseValueAxis()).not.toBe(baseValueAxis());
    expect(baseSeries()).not.toBe(baseSeries());
  });
});
