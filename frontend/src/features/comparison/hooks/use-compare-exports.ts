import { useCallback, useState } from 'react';
import type { ExportMetricPanelInput } from '@/components/charts/export-run-chart';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { CompareAlignment } from '../lib/compare-alignment';
import type { CohortPanel } from '../lib/compare-cohort';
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
  alignment: CompareAlignment;
  cohortName: string;
  provenance?: LiveComparisonSnapshot;
  comparison?: RunComparisonResponse | null;
  columns: readonly CompareColumn[];
  metrics: readonly TreatmentSummaryMetric[];
  spread: TreatmentSpread;
}

export interface CompareExports {
  exportPanel: (panel: CohortPanel, chart: ExportMetricPanelInput['chart']) => void;
  exportCsv: (code: string) => void;
  exportBundle: () => void;
  exportLongCsv: () => void;
  exportSummaryCsv: () => void;
  exportError: string | null;
}

export function useCompareExports({
  panels,
  alignment,
  cohortName,
  provenance,
  comparison,
  columns,
  metrics,
  spread,
}: CompareExportsInput): CompareExports {
  const [exportError, setExportError] = useState<string | null>(null);

  const exportPanel = useCallback(
    (panel: CohortPanel, chart: ExportMetricPanelInput['chart']) => {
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
            chart,
          });
        } catch (err) {
          logError(err, { metric: panel.code, operation: 'exportCohortPanel' });
          setExportError(
            'The panel could not be exported. Try again; if it keeps failing, reload the page.'
          );
        }
      })();
    },
    [provenance]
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
