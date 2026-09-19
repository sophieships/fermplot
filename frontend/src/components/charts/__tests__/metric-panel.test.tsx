import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

// Mocked: happy-dom cannot paint a canvas, and these tests read the panel chrome.
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="metric-panel-chart" />,
}));

import { MetricPanel, type MetricPanelProps } from '../metric-panel';

function chart(
  overrides: Partial<MetricPanelProps['chart']> = {}
): MetricPanelProps['chart'] {
  return {
    metricName: 'OD600',
    unit: 'AU',
    points: [
      [0, 0.4],
      [12, 1.8],
    ],
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    events: [],
    productionBand: null,
    xDomain: [0, 12],
    xMode: 'relative',
    clockOriginMs: null,
    slot: 0,
    ...overrides,
  };
}

function renderPanel(props: Partial<MetricPanelProps> = {}) {
  return render(
    <MetricPanel chart={chart()} groupId="panels" footnote="showing 2 points" {...props} />
  );
}

async function openMenu() {
  await userEvent.setup().click(screen.getByRole('button', { name: 'OD600 panel menu' }));
}

describe('MetricPanel y axis scale (#803)', () => {
  it('offers the scale only when the page can act on it', async () => {
    renderPanel();
    await openMenu();

    expect(screen.queryByRole('menuitemradio', { name: 'Log₁₀' })).not.toBeInTheDocument();
  });

  it('reports the reader’s choice from the panel menu', async () => {
    const onYScaleChange = vi.fn();
    renderPanel({ onYScaleChange });
    await openMenu();

    await userEvent.setup().click(screen.getByRole('menuitemradio', { name: 'Log₁₀' }));

    expect(onYScaleChange).toHaveBeenCalledWith('log');
  });

  it('tags the header while the axis is logarithmic', () => {
    const { rerender } = renderPanel();
    expect(screen.queryByTitle('Logarithmic y axis, base 10')).not.toBeInTheDocument();

    rerender(
      <MetricPanel
        chart={chart({ yScale: 'log' })}
        groupId="panels"
        footnote="showing 2 points"
      />
    );
    expect(screen.getByTitle('Logarithmic y axis, base 10')).toHaveTextContent('log');
  });

  it('says how many points the log axis left out', () => {
    renderPanel({
      chart: chart({
        yScale: 'log',
        points: [
          [0, 0.4],
          [6, 0],
          [12, -1],
        ],
      }),
    });

    expect(screen.getByText('2 nonpositive points not drawn on the log axis')).toBeInTheDocument();
  });

  it('explains an empty log view and names the way back', () => {
    renderPanel({
      chart: chart({
        yScale: 'log',
        points: [
          [0, 0],
          [12, -1],
        ],
      }),
    });

    expect(
      screen.getByText('No positive values to draw on a log axis. Choose Linear from the panel menu.')
    ).toBeInTheDocument();
    expect(screen.getByTestId('metric-panel-chart')).toBeInTheDocument();
  });
});
