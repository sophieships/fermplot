import { describe, expect, it } from 'vitest';
import { buildMetricPanelOption, PANEL_WIDTH } from '../metric-panel-option';
import {
  metricPanelInput as input,
  renderedTexts,
  renderMetricPanelSvg as renderSvg,
} from './fixtures/metric-panel-svg';

function xTickLabels(svg: string): string[] {
  return [
    ...svg.matchAll(/<text[^>]*text-anchor="middle"[^>]*font-family: monospace;[^>]*>([^<]+)</g),
  ].map((match) => match[1]);
}

describe('metric panel x axis', () => {
  it('names the x axis after what the hours count from, and the y axis after the unit', () => {
    const texts = renderedTexts(
      renderSvg(buildMetricPanelOption(input({ unit: 'g/L', xAxisName: 'Hours from inoculation' })))
    );

    expect(texts).toContain('Hours from inoculation');
    expect(texts).toContain('g/L');
  });

  it('names the x axis clock time in clock mode, and leaves a unitless y axis untitled', () => {
    const texts = renderedTexts(
      renderSvg(buildMetricPanelOption(input({ metricName: 'pH', unit: null, xMode: 'clock' })))
    );

    expect(texts).toContain('Clock time');
    expect(texts).not.toContain('pH');
  });

  it.each(['relative', 'clock'] as const)(
    'labels the ticks in a one-hour window with distinct elapsed hours in %s mode without an origin',
    (xMode) => {
      const option = buildMetricPanelOption(
        input({ xDomain: [12, 13], xMode, clockOriginMs: null })
      );

      const ticks = xTickLabels(renderSvg(option));

      expect(ticks).toEqual(expect.arrayContaining(['12', '12.2']));
      expect(ticks).toEqual([...new Set(ticks)]);
    }
  );

  it('labels a multi-day window in whole hours and shows decimals after zooming', () => {
    const option = buildMetricPanelOption(input({ xDomain: [0, 120] }));
    const width = 500;

    const full = xTickLabels(renderSvg(option, width));
    const zoomed = xTickLabels(renderSvg(option, width, [12, 13]));

    expect(full).toEqual(['0', '20', '40', '60', '80', '100']);
    expect(zoomed).toEqual(['12', '12.2', '12.4', '12.6', '12.8']);
  });

  it('does not label the domain end, and keeps the one at t = 0', () => {
    const ticks = xTickLabels(renderSvg(buildMetricPanelOption(input({ xDomain: [0, 64] }))));

    expect(ticks).toContain('0');
    expect(ticks).not.toContain('64');
  });

  it('keeps every tick inside the panel it is drawn in', () => {
    const svg = renderSvg(buildMetricPanelOption(input({ xDomain: [0, 312] })));
    const xs = [...svg.matchAll(/\bx="(-?[\d.]+)"(?:[^>]*transform="translate\((-?[\d.]+))?/g)].map(
      (match) => Number(match[1]) + Number(match[2] ?? 0)
    );

    expect(xs.length).toBeGreaterThan(0);
    for (const x of xs) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(PANEL_WIDTH);
    }
  });
});
