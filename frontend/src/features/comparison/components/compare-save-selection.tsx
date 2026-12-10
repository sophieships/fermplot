import { SaveEvidenceDialog } from '@/features/boards';
import type { CohortPanel } from '../lib/compare-cohort';
import {
  type CompareSelection,
  compareEvidenceDraft,
  compareEvidenceLimitReason,
} from '../lib/compare-evidence';

export function CompareSaveSelection({
  comparison,
  panels,
  ...selection
}: Omit<CompareSelection, 'comparison'> & {
  comparison: CompareSelection['comparison'] | null;
  panels: readonly CohortPanel[];
}) {
  const hasChannelPanel = panels.some(({ treatment, offline }) =>
    treatment ? treatment.grid.panel.source_kind === 'timeseries' : !offline
  );
  const disabledReason =
    compareEvidenceLimitReason(selection.runIds.length) ??
    (comparison && panels.length > 0 && !hasChannelPanel
      ? 'Saved selections hold sensor channels only.'
      : undefined);
  return (
    <SaveEvidenceDialog
      variant="default"
      disabled={!comparison || !hasChannelPanel || !!disabledReason}
      disabledReason={disabledReason}
      build={() => (comparison ? compareEvidenceDraft({ ...selection, comparison }) : null)}
    />
  );
}
