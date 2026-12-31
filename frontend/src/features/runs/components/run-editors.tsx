import type { RunDetail } from '@/lib/api/endpoints/runs';
import { RunCalibrationsDialog } from './run-calibrations-dialog';
import { RunOpeningAmountsDialog } from './run-opening-amounts-dialog';
import { RunOrganismDialog } from './run-organism-dialog';
import { RunSolutionsDialog } from './run-solutions-dialog';
import { RunVolumeDialog } from './run-volume-dialog';

export type RunEditor = 'organism' | 'volume' | 'solutions' | 'calibrations' | 'openingAmounts';

export default function RunEditors({
  run,
  editor,
  onClose,
  canEdit,
}: {
  run: RunDetail;
  editor: RunEditor | null;
  onClose: () => void;
  canEdit: boolean;
}) {
  return (
    <>
      <RunOrganismDialog run={run} open={editor === 'organism'} onOpenChange={onClose} />
      <RunVolumeDialog runId={run.id} open={editor === 'volume'} onOpenChange={onClose} />
      <RunSolutionsDialog runId={run.id} open={editor === 'solutions'} onOpenChange={onClose} />
      <RunCalibrationsDialog run={run} open={editor === 'calibrations'} onOpenChange={onClose} />
      {editor === 'openingAmounts' && (
        <RunOpeningAmountsDialog runId={run.id} canEdit={canEdit} onClose={onClose} />
      )}
    </>
  );
}
