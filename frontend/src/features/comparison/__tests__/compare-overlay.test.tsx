import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CompareOverlay } from '../components/compare-overlay';
import type { CohortPanel } from '../lib/compare-cohort';
import type { CompareOverlayOption } from '../lib/compare-overlay-option';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';

const charted = vi.hoisted(() => ({ option: null as CompareOverlayOption | null }));
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({ option }: { option: CompareOverlayOption }) => {
    charted.option = option;
    return <div data-testid="overlay-chart" />;
  },
}));

function panel(code: string, name: string, unit: string): CohortPanel {
  return runAPanel({ code, name, unit }, [cohortSample()], [0, 2]);
}

const PANELS = [
  panel('do', 'DO', '%'),
  panel('temp', 'Temperature', '°C'),
  panel('agitation', 'Agitation', 'rpm'),
  panel('weight', 'Vessel Weight', 'kg'),
];

function renderOverlay(panels = PANELS) {
  return render(
    <CompareOverlay
      panels={panels}
      cohortRunCount={1}
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      eventBands={[]}
      slotColor={() => 'rgb(0, 0, 0)'}
      highlightRunId={null}
    />
  );
}

function plottedNames() {
  return screen.getAllByTestId('overlay-metric-key').map((key) => key.textContent);
}

describe('CompareOverlay metric picker (#895)', () => {
  it('identifies which axis is too wide even without the canvas labels', () => {
    renderOverlay([PANELS[0], { ...PANELS[1], yDomain: [-1e308, 1e308] }]);
    expect(screen.getByRole('img')).toHaveAccessibleName(/Right axis range too wide to draw/);
  });

  it('states the limit and names the metrics it leaves out', () => {
    renderOverlay();

    const picker = screen.getByRole('toolbar', { name: 'Overlay 2 metrics at most' });
    expect(within(picker).getByRole('button', { name: 'Agitation' })).toBeDisabled();
    expect(picker).toHaveAccessibleDescription(
      'Clear a metric to overlay Agitation or Vessel Weight.'
    );
    expect(plottedNames()).toEqual(['DO', 'Temperature']);
  });

  it('overlays the metric the user swaps in', async () => {
    const user = userEvent.setup();
    renderOverlay();
    const picker = screen.getByRole('toolbar', { name: 'Overlay 2 metrics at most' });

    await user.click(within(picker).getByRole('button', { name: 'DO' }));
    await user.click(within(picker).getByRole('button', { name: 'Vessel Weight' }));

    expect(plottedNames()).toEqual(['Temperature', 'Vessel Weight']);
    expect(within(picker).getByRole('button', { name: 'DO' })).toBeDisabled();
  });
});

it('keeps the first elapsed tick visible and aligns its label inside the Overlay grid', () => {
  const samples = [cohortSample({ hours: 123456.78912345 }), cohortSample({ hours: 123480 })];
  renderOverlay([runAPanel({ code: 'do', name: 'DO', unit: '%' }, samples, [0, 2])]);

  expect(charted.option?.xAxis).toMatchObject({
    min: 123456.78912345,
    axisLabel: { showMinLabel: true, alignMinLabel: 'left' },
  });
});
