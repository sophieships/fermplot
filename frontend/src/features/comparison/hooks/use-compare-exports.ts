import { useCallback, useState } from 'react';
import type { MetricPanelEventBand, YAxisScale } from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { alignmentAxisMode, type CompareAlignment } from '../lib/compare-alignment';
import { type CohortPanel, cohortPanelXAxisName } from '../lib/compare-cohort';
import {
  downloadCohortBundleCsv,
  downloadCohortLongCsv,
  downloadCohortPanelCsv,
  downloadTreatmentCsv,
  treatmentSeriesCsv,
  treatmentSummaryCsv,
} from '../lib/compare-export';
import type { CompareColumn } from '../lib/compare-summary';

import type { LiveComparisonSnapshot } from '../lib/comparison-provenance';
import { treatmentPanelLayers } from '../lib/treatment-chart';
import type { TreatmentSpread } from '../lib/treatment-statistics';
import { type TreatmentSummaryMetric, treatmentSummaryColumns } from '../lib/treatment-summary';

export interface CompareExportsInput {
  panels: readonly CohortPanel[];
  xDomain: [number, number] | null;
  eventBands: readonly MetricPanelEventBand[];
  alignment: CompareAlignment;
  cohortName: string;
  provenance?: LiveComparisonSnapshot;
  comparison?: RunComparisonResponse | null;
  columns: readonly CompareColumn[];
  metrics: readonly TreatmentSummaryMetric[];
  spread: TreatmentSpread;
}

export interface CompareExports {
  exportPanel: (code: string, yScale: YAxisScale) => void;
  exportCsv: (code: string) => void;
  exportBundle: () => void;
  exportLongCsv: () => void;
  exportSummaryCsv: () => void;
  exportError: string | null;
}

export function useCompareExports({
  panels,
  xDomain,
  eventBands,
  alignment,
  cohortName,
  provenance,
  comparison,
  columns,
  metrics,
  spread,
}: CompareExportsInput): CompareExports {
  const [exportError, setExportError] = useState<string | null>(null);
  const axisMode = alignmentAxisMode(alignment);

  const exportPanel = useCallback(
    (code: string, yScale: YAxisScale) => {
      const panel = panels.find((entry) => entry.code === code);
      if (!panel || !xDomain) return;
      void (async () => {
        try {
          setExportError(null);
          // Imported on demand: a static import would put the export module's ECharts instance in the page chunk.
          const { exportMetricPanelChart } = await import('@/components/charts/export-run-chart');
          const pngProvenance = provenance && {
            series_representation: provenance.series_representation,
            input_revisions: provenance.input_revisions,
            calculation_version: provenance.calculation_version,
            catalog_fingerprint: provenance.catalog_fingerprint,
            fingerprint: provenance.fingerprint,
            series_descriptors: panel.series.flatMap(({ descriptor }) =>
              descriptor ? [descriptor] : []
            ),
          };
          exportMetricPanelChart({
            // Just `cohort`: the builder appends the metric, and passing it here filed the PNG as `cohort-x-x`.
            runName: 'cohort',
            provenance: pngProvenance,
            extraSeries: treatmentPanelLayers(panel),
            chart: {
              metricName: panel.name,
              unit: panel.unit,
              series: panel.series.map((entry) => ({
                key: entry.seriesId,
                name: entry.seriesName,
                slot: entry.slot,
                dash: entry.dash,
                points: entry.points,
                gapSpans: entry.gapSpans,
                assayPoints: entry.assayPoints,
                flaggedPoints: entry.flaggedPoints,
              })),
              // Ignored beside `series`, which carries each run's own.
              flaggedPoints: [],
              events: [],
              eventBands: panel.canUseRunAnnotations ? eventBands : [],
              productionBand: null,
              xDomain,
              yDomain: panel.yDomain,
              yScale,
              xMode: axisMode,
              xAxisName: cohortPanelXAxisName(panel),
              // Clock mode already plots hours since the epoch, so its origin is zero.
              clockOriginMs: axisMode === 'clock' ? 0 : null,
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
    [panels, xDomain, eventBands, axisMode, provenance]
  );

  const exportCsv = useCallback(
    (code: string) => {
      const panel = panels.find((entry) => entry.code === code);
      if (!panel) return;
      try {
        setExportError(null);
        if (panel.treatment)
          downloadTreatmentCsv(treatmentSeriesCsv([panel], spread, provenance), panel.name);
        else downloadCohortPanelCsv(panel, alignment, provenance);
      } catch (err) {
        logError(err, { metric: code, operation: 'exportCohortCsv' });
        setExportError('The CSV could not be written. Try again.');
      }
    },
    [panels, alignment, provenance, spread]
  );

  const exportBundle = useCallback(() => {
    if (panels.length === 0) return;
    try {
      setExportError(null);
      if (comparison?.request.group_by === 'treatment') {
        downloadTreatmentCsv(treatmentSeriesCsv(panels, spread, provenance), cohortName);
      } else downloadCohortBundleCsv(panels, alignment, cohortName, provenance);
    } catch (err) {
      logError(err, { operation: 'exportCohortBundle' });
      setExportError('The CSV could not be written. Try again.');
    }
  }, [panels, alignment, cohortName, provenance, comparison, spread]);

  const exportLongCsv = useCallback(() => {
    if (panels.length === 0) return;
    try {
      setExportError(null);
      downloadCohortLongCsv(panels, alignment, cohortName, provenance);
    } catch (err) {
      logError(err, { operation: 'exportCohortLongCsv' });
      setExportError('The CSV could not be written. Try again.');
    }
  }, [panels, alignment, cohortName, provenance]);

  const exportSummaryCsv = useCallback(() => {
    if (!comparison?.treatments) return;
    try {
      setExportError(null);
      const summary = treatmentSummaryColumns(comparison, panels, columns, metrics);
      downloadTreatmentCsv(
        treatmentSummaryCsv(
          comparison.treatments,
          summary,
          spread,
          comparison.t_quantiles,
          provenance
        ),
        `${cohortName}-summary`
      );
    } catch (err) {
      logError(err, { operation: 'exportTreatmentSummary' });
      setExportError('The CSV could not be written. Try again.');
    }
  }, [comparison, panels, columns, metrics, cohortName, provenance, spread]);

  return { exportPanel, exportCsv, exportBundle, exportLongCsv, exportSummaryCsv, exportError };
}
