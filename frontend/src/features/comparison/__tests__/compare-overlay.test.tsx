import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { CompareOverlay } from '../components/compare-overlay';
import type { CohortPanel } from '../lib/compare-cohort';

// happy-dom cannot paint a canvas; these tests read the picker and the axis key around it.
vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="overlay-chart" />,
}));

function panel(code: string, name: string, unit: string): CohortPanel {
  return {
    metricCode: code,
    coordinateKey: 'run_relative',
    coordinateLabel: 'Hours from the persisted run origin',
    canUseRunAnnotations: true,
    code,
    name,
    unit,
    series: [
      {
        seriesId: code,
        acquisitionId: FIXTURE_ACQUISITION_ID,
        descriptor: fixtureDescriptor('run-a'),
        seriesName: 'run_a',
        runId: 'run-a',
        runName: 'run_a',
        slot: 0,
        reusesColor: false,
        samples: [
          {
            observationOrigin: fixtureOrigin(),
            timestampUtc: null,
            hours: 0,
            timeHours: 0,
            value: 1,
            quality: 'good',
            gapAfter: false,
          },
        ],
        points: [[0, 1]],
        gapSpans: [],
        assayPoints: [],
        flaggedPoints: [],
        unit,
        pointCount: 1,
        originalPointCount: 1,
        downsampled: false,
        toleranceHours: 3,
      },
    ],
    excluded: [],
    converted: [],
    yDomain: [0, 2],
    offline: false,
  };
}

const PANELS = [
  panel('do', 'DO', '%'),
  panel('temp', 'Temperature', '°C'),
  panel('agitation', 'Agitation', 'rpm'),
  panel('weight', 'Vessel Weight', 'kg'),
];

function renderOverlay() {
  return render(
    <CompareOverlay
      panels={PANELS}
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
  it('states the limit and names the metrics it leaves out', () => {
    renderOverlay();

    const picker = screen.getByRole('group', { name: 'Overlay 2 metrics at most' });
    expect(within(picker).getByRole('button', { name: 'Agitation' })).toBeDisabled();
    expect(picker).toHaveAccessibleDescription(
      'Clear a metric to overlay Agitation or Vessel Weight.'
    );
    expect(plottedNames()).toEqual(['DO', 'Temperature']);
  });

  it('overlays the metric the user swaps in', async () => {
    const user = userEvent.setup();
    renderOverlay();
    const picker = screen.getByRole('group', { name: 'Overlay 2 metrics at most' });

    await user.click(within(picker).getByRole('button', { name: 'DO' }));
    await user.click(within(picker).getByRole('button', { name: 'Vessel Weight' }));

    expect(plottedNames()).toEqual(['Temperature', 'Vessel Weight']);
    expect(within(picker).getByRole('button', { name: 'DO' })).toBeDisabled();
  });
});
