import { useCallback, useState } from 'react';
import { excludedNotes, type PanelContext } from '@/components/charts/figure-menu';
import { logError } from '@/lib/error-utils';
import { comparisonRunNames } from '@/lib/treatment-exclusions';
import type { CompareAlignment } from '../lib/compare-alignment';
import { type CohortPanel, cohortPanelFootnote } from '../lib/compare-cohort';
import {
  downloadCohortBundleCsv,
  downloadCohortLongCsv,
  downloadCohortPanelCsv,
  downloadComparisonCsv,
  treatmentSeriesCsv,
  treatmentSummaryCsv,
} from '../lib/compare-export';
import type { CompareColumn } from '../lib/compare-summary';
import { matchesTreatmentPanel, treatmentMembers } from '../lib/compare-treatments';

import type { ComparisonProvenance } from '../lib/comparison-provenance';
import {
  type TreatmentComparison,
  type TreatmentSpread,
  treatmentBandLabels,
} from '../lib/treatment-statistics';
import { type TreatmentSummaryMetric, treatmentSummaryColumns } from '../lib/treatment-summary';

export interface CompareExportsInput {
  panels: readonly CohortPanel[];
  alignment: CompareAlignment;
  cohortName: string;
  provenance?: ComparisonProvenance;
  comparison?:
    | (TreatmentComparison & {
        quality_exclusions?: PanelContext['exclusions'];
        eligibility_exclusions?: PanelContext['exclusions'];
      })
    | null;
  columns: readonly CompareColumn[];
  metrics: readonly TreatmentSummaryMetric[];
  spread: TreatmentSpread;
}

export interface CompareExports {
  figure: PanelContext & {
    panelNotes: (panel: CohortPanel) => string[];
    overlayNotes: (code: string) => string[];
  };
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

  const exportCsv = useCallback(
    (code: string) => {
      const panel = panels.find((entry) => entry.code === code);
      if (!panel) return;
      try {
        setExportError(null);
        if (panel.treatment)
          downloadComparisonCsv(treatmentSeriesCsv([panel], spread, provenance), panel.name);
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
      if (panels[0].treatment) {
        downloadComparisonCsv(treatmentSeriesCsv(panels, spread, provenance), cohortName);
      } else downloadCohortBundleCsv(panels, alignment, cohortName, provenance);
    } catch (err) {
      logError(err, { operation: 'exportCohortBundle' });
      setExportError('The CSV could not be written. Try again.');
    }
  }, [panels, alignment, cohortName, provenance, spread]);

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
      downloadComparisonCsv(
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

  const exclusions = [
    ...(comparison?.quality_exclusions ?? []),
    ...(comparison?.eligibility_exclusions ?? []),
  ];
  const runNames = comparison ? comparisonRunNames(comparison) : new Map<string, string>();
  const panelNotes = (panel: CohortPanel) => {
    const treatment = panel.treatment;
    const descriptors = panel.series.flatMap((entry) =>
      entry.descriptor ? [entry.descriptor] : []
    );
    if (treatment && comparison) {
      descriptors.push(
        ...treatmentMembers(comparison, treatment.grid).map((entry) => entry.descriptor)
      );
      // A treatment can be returned without its individual curves.
      const members = new Set(treatment.lines.flatMap((line) => line.run_ids));
      for (const entry of exclusions) {
        if (
          'descriptor' in entry &&
          members.has(entry.run_id) &&
          matchesTreatmentPanel(entry.descriptor, treatment.grid.panel)
        )
          descriptors.push(entry.descriptor);
      }
    }
    return [
      ...(panel.treatment ? [treatmentBandLabels[spread]] : []),
      ...excludedNotes(exclusions, panel.metricCode, descriptors, runNames),
    ];
  };
  return {
    figure: {
      name: cohortName,
      provenance,
      panelNotes,
      overlayNotes: (code) => {
        const panel = panels.find((p) => p.code === code);
        if (!panel) return [];
        const footnote = cohortPanelFootnote(panel);
        return [...(footnote ? [footnote] : []), ...panelNotes(panel)].map(
          (note) => panel.name + ' · ' + note
        );
      },
    },
    exportCsv,
    exportBundle,
    exportLongCsv,
    exportSummaryCsv,
    exportError,
  };
}
