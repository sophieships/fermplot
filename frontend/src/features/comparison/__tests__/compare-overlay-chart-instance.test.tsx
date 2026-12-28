import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { finishRendering, liveChart } from '@/__tests__/echarts-core-double';
import { type CohortPanel, cohortXDomain } from '../lib/compare-cohort';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';
import { cohortSample, runAPanel } from './cohort-panel-fixtures';
import { mockTreatments, RUN_A, series } from './compare-view-fixtures';

// The real `echarts-for-react`, which builds a throwaway chart before the one it keeps; only
// ECharts itself is replaced, since happy-dom cannot paint a canvas.
vi.mock('echarts/core', async (importOriginal) => {
  const { format } = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return { ...echartsCore, format };
});

import { CohortPanelGrid } from '../components/cohort-panel-grid';
import { CompareOverlay } from '../components/compare-overlay';

function twoRunPanel(): CohortPanel {
  const panel = runAPanel(
    { code: 'titer', name: 'Titer', unit: 'g/L' },
    [cohortSample(), cohortSample({ hours: 12, timeHours: 12, value: 2 })],
    [0, 3]
  );
  const [runA] = panel.series;
  return {
    ...panel,
    series: [
      runA,
      {
        ...runA,
        seriesId: 'titer-b',
        seriesName: 'run_b',
        runId: 'run-b',
        runName: 'run_b',
        slot: 1,
      },
    ],
  };
}

function lineOpacity(name: string) {
  return (liveChart().series(name)?.lineStyle as { opacity?: number } | undefined)?.opacity;
}

it('fades the runs behind the pinned run once the chart echarts-for-react keeps is ready', async () => {
  render(
    <CompareOverlay
      panels={[twoRunPanel()]}
      cohortRunCount={2}
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      eventBands={[]}
      slotColor={() => 'rgb(0, 0, 0)'}
      highlightRunId="run-a"
    />
  );
  await finishRendering();

  expect(lineOpacity('run_b — Titer')).toBe(0.15);
  expect(lineOpacity('run_a — Titer')).toBe(1);
});

it.each(['grid', 'overlay'])(
  'keeps the %s zoom when members outlast the treatment grid',
  async (layout) => {
    const { grouped: comparison } = mockTreatments([3]);
    comparison.treatment_grids![0].times = [0, 23.7];
    comparison.series = comparison.runs.map(({ id }) =>
      series(id, { descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null } })
    );
    function chart(showMembers: boolean) {
      const panels = treatmentPanels(
        {
          comparison,
          metricCodes: ['product_concentration'],
          runIds: comparison.request.run_ids,
          units: 'strict',
        },
        cohortTreatments(comparison),
        'sd',
        showMembers
      );
      const props = {
        panels,
        cohortRunCount: 1,
        group: 'treatment' as const,
        xDomain: cohortXDomain(panels)!,
        xMode: 'relative' as const,
        clockOriginMs: null,
        eventBands: [],
        slotColor: () => 'blue',
        highlightRunId: null,
      };
      return layout === 'overlay' ? (
        <CompareOverlay {...props} />
      ) : (
        <CohortPanelGrid
          {...props}
          groupId="zoom"
          units="strict"
          onExportPanel={vi.fn()}
          onViewAsTable={vi.fn()}
        />
      );
    }

    const { rerender } = render(chart(false));
    await screen.findByRole('img');
    await finishRendering();
    liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });
    for (const showMembers of [true, false]) {
      rerender(chart(showMembers));
      expect(liveChart().getOption().xAxis).toMatchObject([{ min: 0, max: 23.7 }]);
      expect(liveChart().zoomWindow()).toMatchObject({ start: 25, end: 75 });
    }
  }
);
