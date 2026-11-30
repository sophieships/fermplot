'use client';

import { useId, useState } from 'react';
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
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { countLabel, pluralize } from '@/lib/count-label';
import type { RunView } from '../types';

export const ARCHIVE_NAMES_SHOWN = 10;

interface ArchiveRunsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runs: readonly RunView[];
  archiving: boolean;
  onConfirm: (reason: string) => void;
}

// Never "Delete": `DELETE /runs/{id}` sets `status = 'archived'` and hard-deletes nothing.
export function ArchiveRunsDialog({
  open,
  onOpenChange,
  runs,
  archiving,
  onConfirm,
}: ArchiveRunsDialogProps) {
  const [reason, setReason] = useState('');
  const reasonId = useId();
  const hintId = useId();

  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (open) setReason('');
  }

  const count = runs.length;
  const overflow = count - ARCHIVE_NAMES_SHOWN;

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Archive {countLabel(count, 'run')}?</AlertDialogTitle>
          <AlertDialogDescription>
            Nothing is deleted — filter by the archived status to find and restore them.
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

        <div className="flex flex-col gap-1.5">
          <Label htmlFor={reasonId}>Reason</Label>
          <Input
            id={reasonId}
            type="text"
            value={reason}
            required
            aria-describedby={hintId}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Superseded by the repeat campaign"
          />
          <span id={hintId} className="text-muted-foreground text-xs">
            Recorded in the audit trail beside your name.
          </span>
        </div>

        <AlertDialogFooter>
          <AlertDialogCancel disabled={archiving}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={archiving || reason.trim().length === 0}
            // The action closes the dialog by default; archiving is asynchronous, so the caller owns `open`.
            onClick={(event) => {
              event.preventDefault();
              onConfirm(reason.trim());
            }}
          >
            {archiving ? 'Archiving…' : `Archive ${pluralize(count, 'run')}`}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
