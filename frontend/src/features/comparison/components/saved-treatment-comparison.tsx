import { useId, useMemo, useState } from 'react';
import { EligibilityExclusionNotice } from '@/components/charts/eligibility-exclusion-notice';
import { QualityExclusionNotice } from '@/components/charts/quality-exclusion-notice';
import { useSlotColor } from '@/lib/chart-theme';
import { comparisonRunNames } from '@/lib/treatment-exclusions';
import type { TreatmentComparisonPayload } from '@/lib/validation/treatment-comparison.schema';
import { metricOption } from '../hooks/use-cohort-metrics';
import { useCompareExports } from '../hooks/use-compare-exports';
import { useRunHighlight } from '../hooks/use-run-highlight';
import { eventAlignmentId } from '../lib/compare-alignment';
import { cohortXDomain } from '../lib/compare-cohort';
import { cohortTreatments, treatmentEventBands, treatmentPanels } from '../lib/compare-treatments';
import { comparisonExclusions } from '../lib/comparison-exclusions';
import { comparisonDiagnostics } from '../lib/comparison-warnings';
import { CohortPanelGrid } from './cohort-panel-grid';
import { CohortTableSheet } from './cohort-table-sheet';
import { CompareAxisNote } from './compare-axis-note';
import { CompareOverlay } from './compare-overlay';
import { TreatmentStrip } from './treatment-strip';
import { TreatmentSummaryTable } from './treatment-summary-table';

function savedView(payload: TreatmentComparisonPayload) {
  const { display, request } = payload;
  const comparison = { ...payload, series: [] };
  const options = payload.metrics.map(metricOption);
  const metrics = (request.metrics ?? options.map(({ code }) => code)).flatMap((code) =>
    options.filter((metric) => metric.code === code)
  );
  const treatments = cohortTreatments(comparison);
  const panelsFor = (units: typeof display.units) =>
    treatmentPanels(
      {
        comparison,
        metricCodes: metrics.map(({ code }) => code),
        runIds: request.run_ids,
        units,
      },
      treatments,
      display.spread
    );
  // The table reads every panel the units setting keeps, as Compare's does, drawn or not.
  const tablePanels = panelsFor(display.units);
  const saved = (source: typeof tablePanels) =>
    display.panel_ids.flatMap((id) => {
      const panel = source.find(({ treatment }) => treatment?.grid.panel_id === id);
      return panel ? [{ ...panel, code: id }] : [];
    });
  let panels = saved(tablePanels);
  // A definition can chart a panel that its units setting keeps out of the table.
  if (display.units === 'strict' && panels.length < display.panel_ids.length)
    panels = saved(panelsFor('warn'));
  const xDomain = cohortXDomain(panels);
  const runNames = comparisonRunNames(comparison);
  const exclusions = comparisonExclusions(comparison);
  const drawn = new Set(panels.map(({ treatment }) => treatment?.grid.panel_id));
  const empty = payload.treatment_grids.filter(
    ({ panel_id }) => display.panel_ids.includes(panel_id) && !drawn.has(panel_id)
  );
  return {
    comparison,
    metrics,
    treatments,
    tablePanels,
    panels,
    xDomain,
    runNames,
    exclusions,
    emptyCharts: empty.map(
      ({ panel }) =>
        metrics.find(({ code }) => code === panel.metric_code)?.name ?? panel.metric_code
    ),
    eventBands: treatmentEventBands(panels, xDomain),
    diagnostics: comparisonDiagnostics(comparison, runNames, exclusions),
    columns: display.summary_columns.map(({ metric_code, aggregation, requested_hours }) => ({
      metricCode: metric_code,
      aggregation,
      atHours: requested_hours ?? undefined,
    })),
    provenance: {
      input_revisions: payload.input_revisions,
      calculation_version: payload.calculation_version,
      catalog_fingerprint: payload.catalog_fingerprint,
      fingerprint: payload.fingerprint,
    },
  };
}

/** A saved treatment comparison, drawn from its payload alone by the components Compare uses. */
export function SavedTreatmentComparison({ payload }: { payload: TreatmentComparisonPayload }) {
  const groupId = useId();
  const slotColor = useSlotColor();
  const [tableCode, setTableCode] = useState<string | null>(null);
  const view = useMemo(() => savedView(payload), [payload]);
  const { comparison, metrics, treatments, panels, xDomain, runNames, eventBands, columns } = view;
  const { spread, units, view: viewMode } = payload.display;
  const highlight = useRunHighlight(useMemo(() => treatments.map(({ id }) => id), [treatments]));
  const anchor = payload.event_alignment;
  const { figure, exportCsv, exportError } = useCompareExports({
    panels,
    alignment: anchor?.event_kind ? eventAlignmentId(anchor.event_kind) : 'elapsed',
    cohortName: payload.experiment.name,
    provenance: view.provenance,
    comparison,
    columns,
    metrics,
    spread,
  });
  const chart = xDomain && {
    panels,
    cohortRunCount: treatments.length,
    group: 'treatment' as const,
    xDomain,
    xMode: 'relative' as const,
    clockOriginMs: null,
    eventBands,
    slotColor,
    highlightRunId: highlight.runId,
  };
  return (
    <div className="min-w-0 space-y-3">
      <TreatmentStrip
        treatments={treatments}
        spread={spread}
        runCount={payload.runs.length}
        viewMode={viewMode}
        slotColor={slotColor}
        highlight={highlight}
      />
      {exportError && <output className="block text-sm text-destructive">{exportError}</output>}
      {chart &&
        (viewMode === 'overlay' ? (
          <CompareOverlay {...chart} overlayNotes={figure.overlayNotes} fixed />
        ) : (
          <CohortPanelGrid
            {...chart}
            groupId={groupId}
            units={units}
            figure={figure}
            onExportCsv={exportCsv}
            onViewAsTable={setTableCode}
          />
        ))}
      {view.emptyCharts.length > 0 && (
        <p className="text-xs text-muted-foreground">
          No treatment has a mean to draw for {view.emptyCharts.join(', ')}.
        </p>
      )}
      <EligibilityExclusionNotice exclusions={payload.eligibility_exclusions} runNames={runNames} />
      <QualityExclusionNotice exclusions={payload.quality_exclusions} runNames={runNames} />
      <CompareAxisNote
        exclusions={view.exclusions}
        eventAnchor={anchor?.label ?? anchor?.event_kind ?? null}
        runNames={runNames}
        diagnostics={view.diagnostics}
        cappedOut={0}
      />
      <TreatmentSummaryTable
        comparison={comparison}
        panels={view.tablePanels}
        metrics={metrics}
        columns={columns}
        spread={spread}
      />
      <CohortTableSheet
        panel={panels.find(({ code }) => code === tableCode) ?? null}
        xMode="relative"
        spread={spread}
        clockOriginMs={null}
        onOpenChange={(open) => !open && setTableCode(null)}
      />
    </div>
  );
}
