import { useId, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
  type ChangeReason,
  type RequiredChangeReason,
  toRequiredChangeReasonPayload,
} from '@/lib/change-reason';
import { countLabel, pluralize } from '@/lib/count-label';
import type { RunView } from '@/lib/run-types';

export const ARCHIVE_NAMES_SHOWN = 10;

interface ArchiveRunsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runs: readonly RunView[];
  archiving: boolean;
  onConfirm: (changeReason: RequiredChangeReason) => void;
}

// Never "Delete": `DELETE /runs/{id}` sets `status = 'archived'` and hard-deletes nothing.
export function ArchiveRunsDialog({
  open,
  onOpenChange,
  runs,
  archiving,
  onConfirm,
}: ArchiveRunsDialogProps) {
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const fieldId = useId();

  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (open) {
      setReason(null);
      setNote('');
    }
  }

  const count = runs.length;
  const overflow = count - ARCHIVE_NAMES_SHOWN;
  const payload = toRequiredChangeReasonPayload({
    change_reason: reason,
    change_reason_note: note,
  });

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Archive {countLabel(count, 'run')}?</AlertDialogTitle>
          <AlertDialogDescription>
            Nothing is deleted. Seed links remain visible. Filter by archived status to restore
            runs.
          </AlertDialogDescription>
        </AlertDialogHeader>

        <ul className="max-h-40 list-disc overflow-y-auto pl-5 text-sm">
          {runs.slice(0, ARCHIVE_NAMES_SHOWN).map((run) => (
            <li key={run.id} className="[overflow-wrap:anywhere]">
              {run.name}
            </li>
          ))}
          {overflow > 0 ? (
            <li className="text-muted-foreground list-none">and {overflow} more</li>
          ) : null}
        </ul>

        <ChangeReasonField
          idPrefix={fieldId}
          required
          disabled={archiving}
          reason={reason}
          note={note}
          onReasonChange={setReason}
          onNoteChange={setNote}
        />

        <AlertDialogFooter>
          <AlertDialogCancel disabled={archiving}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={archiving || payload === null}
            // The action closes the dialog by default; archiving is asynchronous, so the caller owns `open`.
            onClick={(event) => {
              event.preventDefault();
              if (payload) onConfirm(payload);
            }}
          >
            {archiving ? 'Archiving…' : `Archive ${pluralize(count, 'run')}`}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
