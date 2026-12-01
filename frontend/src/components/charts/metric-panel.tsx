'use client';

import { lazy, Suspense } from 'react';
import type { MetricPanelProps } from './metric-panel-chart';
import { PANEL_CHART_HEIGHT_PX } from './metric-panel-option';

const MetricPanelChart = lazy(() =>
  import('./metric-panel-chart').then((module) => ({ default: module.MetricPanel }))
);

/** One metric on one axis, in one card (#568). ECharts loads with the first panel drawn. */
export function MetricPanel(props: MetricPanelProps) {
  return (
    <Suspense
      fallback={
        <section aria-hidden="true" className="rounded-lg border bg-card px-3 py-2.5">
          <div className="h-6" />
          <div className="mt-1" style={{ height: PANEL_CHART_HEIGHT_PX }} />
        </section>
      }
    >
      <MetricPanelChart {...props} />
    </Suspense>
  );
}
