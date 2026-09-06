import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CohortPanelGrid } from '../components/cohort-panel-grid';
import type { CohortPanel } from '../lib/compare-cohort';

vi.mock('@/components/charts/metric-panel', () => ({
  MetricPanel: ({
    chart,
    onCursorChange,
  }: {
    chart: { series?: { flaggedPoints?: { quality: string }[] }[] };
    onCursorChange?: (hours: number | null) => void;
  }) => (
    <button
      type="button"
      data-testid="metric-panel"
      data-flagged={(chart.series ?? [])
        .flatMap((entry) => entry.flaggedPoints ?? [])
        .map((point) => point.quality)
        .join(',')}
      onClick={() => onCursorChange?.(70)}
    />
  ),
}));

const PANEL: CohortPanel = {
  metricCode: 'titer',
  coordinateKey: 'run_relative',
  coordinateLabel: 'Hours from the persisted run origin',
  canUseRunAnnotations: true,
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      seriesId: 'run-a',
      acquisitionId: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor('run-a'),
      seriesName: 'run_a',
      runId: 'run-a',
      runName: 'run_a',
      slot: 0,
      dashed: false,
      samples: [
        {
          observationOrigin: fixtureOrigin(),
          timestampUtc: null,
          hours: 48,
          value: 4.2,
          quality: 'suspect',
          gapAfter: false,
        },
        {
          observationOrigin: fixtureOrigin(),
          timestampUtc: null,
          hours: 54,
          value: 5.1,
          quality: 'good',
          gapAfter: false,
        },
      ],
      points: [
        [48, 4.2],
        [54, 5.1],
      ],
      gapSpans: [],
      assayPoints: [],
      flaggedPoints: [],
      unit: 'g/L',
      pointCount: 2,
      originalPointCount: 2,
      downsampled: false,
      toleranceHours: 3,
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [4, 6],
  offline: false,
};

function renderGrid(panels: CohortPanel[]) {
  return render(
    <CohortPanelGrid
      panels={panels}
      groupId="cohort-test"
      xDomain={[0, 72]}
      xMode="relative"
      clockOriginMs={null}
      eventBands={[]}
      units="strict"
      slotColor={() => 'rgb(0, 0, 0)'}
      onExportPanel={vi.fn()}
      onExportCsv={vi.fn()}
      onViewAsTable={vi.fn()}
    />
  );
}

describe('CohortPanelGrid flags', () => {
  // Without this the comparison chart draws a default read's `suspect` as ordinary data,
  // which `docs/contracts/run-data.md` forbids.
  it('hands the chart the quality of every non-good point', () => {
    renderGrid([
      {
        ...PANEL,
        series: [
          {
            ...PANEL.series[0],
            flaggedPoints: [
              { hours: 48, value: 4.2, quality: 'suspect' },
              { hours: 54, value: 5.1, quality: 'bad' },
            ],
          },
        ],
      },
    ]);

    expect(screen.getByTestId('metric-panel')).toHaveAttribute('data-flagged', 'suspect,bad');
  });
});

describe('CohortPanelGrid hover', () => {
  it('leaves value and quality glyph blank outside tolerance while naming the nearest time', async () => {
    const user = userEvent.setup();
    render(
      <CohortPanelGrid
        panels={[PANEL]}
        groupId="cohort-test"
        xDomain={[0, 72]}
        xMode="relative"
        clockOriginMs={null}
        eventBands={[]}
        units="strict"
        slotColor={() => 'rgb(0, 0, 0)'}
        onExportPanel={vi.fn()}
        onExportCsv={vi.fn()}
        onViewAsTable={vi.fn()}
      />
    );

    const metricPanel = screen.getByTestId('metric-panel');
    fireEvent.mouseEnter(metricPanel.parentElement as HTMLElement);
    fireEvent.mouseMove(screen.getByTestId('cohort-panel-grid'), {
      clientX: 100,
      clientY: 100,
    });
    await user.click(metricPanel);

    const message = screen.getByText(/no nearby observation · nearest @ 54\.0 h/);
    expect(message).toBeInTheDocument();
    expect(screen.getByTestId('hover-row-value-run-a')).toBeEmptyDOMElement();
    expect(screen.queryByText('Suspect')).not.toBeInTheDocument();
    // The row identifies itself by name, so the message is what gives way.
    expect(message).toHaveClass('truncate');
    expect(screen.getByText('run_a')).toHaveClass('min-w-[40%]', 'shrink-0');
  });
});
