import { DownloadExcel, type MeetingSheetReader } from '@/components/download-excel';
import type { EvidenceOption } from '@/features/artifacts/index';
import { SaveEvidenceDialog } from '@/features/boards';
import type { CohortPanel } from '../lib/compare-cohort';
import {
  type CompareSelection,
  compareEvidenceDraft,
  compareEvidenceLimitReason,
} from '../lib/compare-evidence';
import { overlayChosenPanels } from '../lib/compare-overlay-option';
import {
  requestedTimesLoaded,
  type TreatmentSelection,
  treatmentEvidenceDraft,
  treatmentEvidenceLimitReason,
} from '../lib/treatment-evidence';

type SelectionProps = Omit<TreatmentSelection, 'comparison' | 'drawn' | 'metricNames'> & {
  comparison: CompareSelection['comparison'] | null;
  loading: boolean;
  meeting?: MeetingSheetReader;
  overlayCodes: readonly string[] | null;
};
export function CompareSaveSelection(props: SelectionProps) {
  return (
    <>
      {props.comparison && (
        <DownloadExcel
          meeting={props.meeting}
          disabled={props.loading}
          selection={props.comparison.request}
        />
      )}
      <SaveSelection {...props} />
    </>
  );
}
function SaveSelection({ comparison, loading, overlayCodes, ...view }: SelectionProps) {
  const { panels, metrics, columns } = view;
  const selection = { ...view, metricNames: metrics.map(({ name }) => name) };
  const hasChannelPanel = panels.some(({ treatment, offline }) =>
    treatment ? treatment.grid.panel.source_kind === 'timeseries' : !offline
  );
  const runsReason =
    compareEvidenceLimitReason(selection.runIds.length) ??
    (comparison && panels.length > 0 && !hasChannelPanel
      ? 'Saved selections hold sensor channels only.'
      : undefined);

  if (comparison?.request.group_by !== 'treatment') {
    return (
      <SaveEvidenceDialog
        variant="default"
        disabled={!comparison || !hasChannelPanel || !!runsReason}
        disabledReason={runsReason}
        build={() => (comparison ? compareEvidenceDraft({ ...selection, comparison }) : null)}
      />
    );
  }

  const chosen = new Set<string>(
    selection.viewMode === 'overlay'
      ? overlayChosenPanels(panels, overlayCodes).map(({ code }) => code)
      : panels.map(({ code }) => code)
  );
  const drawn: readonly CohortPanel[] = panels.filter(({ code }) => chosen.has(code));
  const treatmentReason = treatmentEvidenceLimitReason(drawn.length);
  const build = (): EvidenceOption[] => {
    const runs = runsReason ? null : compareEvidenceDraft({ ...selection, comparison });
    return [
      {
        label: 'Treatment comparison',
        ...(treatmentReason
          ? { unavailable: treatmentReason }
          : { handoff: treatmentEvidenceDraft({ ...selection, comparison, drawn }) }),
      },
      {
        label: 'Individual runs',
        ...(runs
          ? { handoff: runs }
          : { unavailable: runsReason ?? 'The individual runs are not loaded.' }),
      },
    ];
  };
  const disabledReason = treatmentReason && runsReason && `${treatmentReason} ${runsReason}`;
  return (
    <SaveEvidenceDialog
      variant="default"
      disabled={
        loading ||
        panels.length === 0 ||
        !requestedTimesLoaded(comparison, metrics, columns) ||
        !!disabledReason
      }
      disabledReason={disabledReason}
      build={build}
    />
  );
}
