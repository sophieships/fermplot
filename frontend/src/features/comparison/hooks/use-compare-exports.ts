'use client';

import { useCallback, useState } from 'react';
import type { MetricPanelEventBand } from '@/components/charts/metric-panel-option';
import { logError } from '@/lib/error-utils';
import { alignmentAxisMode, type CompareAlignment } from '../lib/compare-alignment';
import type { CohortPanel } from '../lib/compare-cohort';
import { downloadCohortBundleCsv, downloadCohortPanelCsv } from '../lib/compare-export';

/**
 * Taking a cohort panel off the screen: a publication PNG, or its numbers as CSV.
 *
 * Both can fail — the PNG's renderer is a lazily-fetched chunk and the CSV is a blob the
 * browser may refuse — and both fail *silently* if nobody says so, which is the worst
 * shape for an action whose whole success signal is a file appearing somewhere else. One
 * message, held here, is what the view puts under the controls.
 */
export interface CompareExportsInput {
  panels: readonly CohortPanel[];
  xDomain: [number, number] | null;
  eventBands: readonly MetricPanelEventBand[];
  /**
   * How the cohort is lined up, which is what a sample's `hours` *means*.
   *
   * The PNG needs it as an axis mode and the CSV needs it as the name of an origin, so
   * the alignment itself is what crosses the boundary rather than either derivative: two
   * arguments could disagree, and the CSV's column heading would then lie about its own
   * numbers.
   */
  alignment: CompareAlignment;
  /** What the cohort is called, which is what its bundle is filed under. */
  cohortName: string;
}

export interface CompareExports {
  exportPanel: (code: string) => void;
  exportCsv: (code: string) => void;
  /** Every panel as one file — see `downloadCohortBundleCsv` for why it is not several. */
  exportBundle: () => void;
  /** What went wrong last, or null. Cleared on the next attempt. */
  exportError: string | null;
}

export function useCompareExports({
  panels,
  xDomain,
  eventBands,
  alignment,
  cohortName,
}: CompareExportsInput): CompareExports {
  const [exportError, setExportError] = useState<string | null>(null);
  const axisMode = alignmentAxisMode(alignment);

  const exportPanel = useCallback(
    (code: string) => {
      const panel = panels.find((entry) => entry.code === code);
      if (!panel || !xDomain) return;
      void (async () => {
        try {
          setExportError(null);
          // Imported on demand: the export module pulls in its own ECharts instance, and a
          // static value import would put it back in the page chunk.
          const { exportMetricPanelChart } = await import('@/components/charts/export-run-chart');
          exportMetricPanelChart({
            // Just `cohort`: the builder appends the metric itself, and passing it here
            // too filed the PNG as `cohort-product-concentration-product-concentration`.
            runName: 'cohort',
            chart: {
              metricName: panel.name,
              unit: panel.unit,
              series: panel.series.map((entry) => ({
                key: entry.runId,
                name: entry.runName,
                slot: entry.slot,
                dashed: entry.dashed,
                points: entry.points,
                assayPoints: entry.assayPoints,
              })),
              events: [],
              eventBands,
              productionBand: null,
              xDomain,
              yDomain: panel.yDomain,
              xMode: axisMode,
              // Clock mode already plots hours since the epoch, so its origin is zero.
              runStartMs: axisMode === 'clock' ? 0 : null,
            },
          });
        } catch (err) {
          logError(err, { metric: code, operation: 'exportCohortPanel' });
          setExportError(
            'The panel could not be exported. Try again; if it keeps failing, reload the page.'
          );
        }
      })();
    },
    [panels, xDomain, eventBands, axisMode]
  );

  const exportCsv = useCallback(
    (code: string) => {
      const panel = panels.find((entry) => entry.code === code);
      if (!panel) return;
      try {
        setExportError(null);
        downloadCohortPanelCsv(panel, alignment);
      } catch (err) {
        logError(err, { metric: code, operation: 'exportCohortCsv' });
        setExportError('The CSV could not be written. Try again.');
      }
    },
    [panels, alignment]
  );

  const exportBundle = useCallback(() => {
    if (panels.length === 0) return;
    try {
      setExportError(null);
      downloadCohortBundleCsv(panels, alignment, cohortName);
    } catch (err) {
      logError(err, { operation: 'exportCohortBundle' });
      setExportError('The CSV could not be written. Try again.');
    }
  }, [panels, alignment, cohortName]);

  return { exportPanel, exportCsv, exportBundle, exportError };
}
