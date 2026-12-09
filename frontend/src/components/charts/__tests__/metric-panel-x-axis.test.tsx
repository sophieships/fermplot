import { describe, expect, it } from 'vitest';
import { PANEL_Y_GUTTER_PX } from '../event-label-placement';
import { buildMetricPanelOption, PANEL_WIDTH } from '../metric-panel-option';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import {
  eventGeometry,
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

describe('the event a metric panel counts hours from', () => {
  it('names the x axis after the event at hour 0 and draws no rule over the y axis for it', () => {
    const svg = renderSvg(buildMetricPanelOption(input()));
    const { rules, labels } = eventGeometry(svg);

    expect(rules.map(({ x }) => x)).not.toContain(PANEL_Y_GUTTER_PX + 0.5);
    expect(rules).toHaveLength(1);
    expect(labels.map((label) => label.text)).toEqual(['Feed start']);
    expect(renderedTexts(svg)).toContain('Hours from inoculation');
  });

  it('keeps the cohort axis title when a band only starts at hour 0', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          xDomain: [-10, 20],
          events: [],
          eventBands: [
            { label: 'Feed start', from: -6, to: 0, everyRun: true },
            { label: 'Antifoam', from: 0, to: 4, everyRun: true },
          ],
          xAxisName: 'Hours from feed start',
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual([
      'Feed start',
      'Antifoam',
    ]);
    expect(renderedTexts(svg)).toContain('Hours from feed start');
  });

  it.each([
    [true, 'Hours from induction', ['Harvest']],
    [false, 'Elapsed hours', ['Induction', 'Harvest']],
  ])(
    'names the cohort axis after a rule at hour 0 only when every run records it (%s)',
    (everyRun, title, labels) => {
      const svg = renderSvg(
        buildMetricPanelOption(
          input({
            events: [],
            eventBands: [
              { label: 'Induction', from: 0, to: 0, everyRun },
              { label: 'Harvest', from: 40, to: 44, everyRun: true },
            ],
            xAxisName: 'Elapsed hours',
          })
        )
      );

      expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual(labels);
      expect(renderedTexts(svg)).toContain(title);
    }
  );

  it('labels events that share hour 0 and leaves the axis title as it was', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [
            { hours: 0, label: 'Inoculation' },
            { hours: 0, label: 'Feed start' },
          ],
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual([
      'Inoculation · Feed start',
    ]);
    expect(renderedTexts(svg)).toContain('Elapsed hours');
  });

  it('keeps the label of a phase that starts at hour 0', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [{ hours: 0, label: 'Inoculation' }],
          productionBand: null,
          phaseBands: [{ label: 'Batch', from: 0, to: 8 }],
        })
      )
    );

    expect(eventGeometry(svg).labels.map((label) => label.text)).toEqual(['Batch']);
    expect(renderedTexts(svg)).toContain('Hours from inoculation');
  });

  it('names the cohort axis after a contamination every run has at hour 0, with no rule for it', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [],
          eventBands: [
            {
              label: 'Contamination detected',
              from: 0,
              to: 0,
              kind: 'contamination_detected',
              everyRun: true,
            },
            { label: 'Harvest', from: 40, to: 44, everyRun: true },
          ],
          xAxisName: 'Hours from contamination detected',
        })
      )
    );
    const { rules, labels } = eventGeometry(svg);

    expect(rules.map(({ x }) => x)).not.toContain(PANEL_Y_GUTTER_PX + 0.5);
    expect(labels.map((label) => label.text)).toEqual(['Harvest']);
    expect(renderedTexts(svg)).toContain('Hours from contamination detected');
  });

  it('keeps the title of a cohort aligned to an event and draws a milestone at its hour 0', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [],
          eventBands: [{ label: 'Transfer', from: 0, to: 0, kind: 'transfer', everyRun: true }],
          xAxisName: 'Hours from Unassigned',
          alignedToEvent: true,
        })
      )
    );
    const { rules, labels } = eventGeometry(svg);

    expect(rules.map(({ x }) => x)).toContain(PANEL_Y_GUTTER_PX + 0.5);
    expect(labels.map((label) => label.text)).toEqual(['Transfer']);
    expect(renderedTexts(svg)).toContain('Hours from Unassigned');
  });

  it('names the axis after the milestone at hour 0 and rings an unrecognised event there', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [
            { hours: 0, label: 'Inoculation', kind: 'inoculation' },
            { hours: 0, label: 'Media fill', kind: 'unassigned' },
          ],
        })
      )
    );
    const ring = new RegExp(
      `A[^"]*"[^>]*fill="${TEST_CHART_THEME.card}" stroke="${TEST_CHART_THEME.event}"`,
      'g'
    );

    expect(eventGeometry(svg).rules).toEqual([]);
    expect(svg.match(ring)).toHaveLength(1);
    expect(renderedTexts(svg)).toContain('Hours from inoculation');
  });

  it('draws an incident at hour 0 that shares its name with the event the axis is named after', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [
            { hours: 0, label: 'Feed start', kind: 'feed_start' },
            { hours: 0, label: 'Feed start', kind: 'foam_out' },
          ],
        })
      )
    );
    const triangle = new RegExp(
      `<path d="M[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+L[\\d.]+ [\\d.]+Z"[^>]*fill="${TEST_CHART_THEME.event}"`,
      'g'
    );

    expect(svg.match(triangle)).toHaveLength(1);
    expect(renderedTexts(svg)).toContain('Hours from feed start');
  });

  it('draws no ring for an unrecognised event the axis is named after', () => {
    const svg = renderSvg(
      buildMetricPanelOption(
        input({
          events: [
            { hours: 0, label: 'Checkpoint', kind: 'unassigned' },
            { hours: 8, label: 'Feed start' },
          ],
        })
      )
    );

    expect(svg).not.toMatch(
      new RegExp(`A[^"]*"[^>]*fill="${TEST_CHART_THEME.card}" stroke="${TEST_CHART_THEME.event}"`)
    );
    expect(renderedTexts(svg)).toContain('Hours from checkpoint');
  });
});
