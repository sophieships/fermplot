'use client';

import { useEffect, useId, useState } from 'react';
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
import type { RunView } from '../types';

/** How many run names the dialog spells out before it starts counting. */
export const ARCHIVE_NAMES_SHOWN = 10;

interface ArchiveRunsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runs: readonly RunView[];
  archiving: boolean;
  /** Called with the reason the archiver typed, which the audit trail records. */
  onConfirm: (reason: string) => void;
}

/**
 * The bulk archive confirmation: what it affects, and why.
 *
 * Never "Delete" — `DELETE /runs/{id}` sets `status = 'archived'` and hard-deletes
 * nothing, so the label has to describe what actually happens. The reason is required
 * here rather than server-side because the route stays callable by clients that predate
 * the field; an archive with no recorded reason is an audit row nobody can act on.
 */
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

  // A reason belongs to one archive, not to the dialog: reopening it over a different
  // selection must not carry the last one's words along.
  useEffect(() => {
    if (open) setReason('');
  }, [open]);

  const count = runs.length;
  const overflow = count - ARCHIVE_NAMES_SHOWN;

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Archive {count} {count === 1 ? 'run' : 'runs'}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            These runs leave the list. Nothing is deleted — filter by the archived status to
            find them again and restore them.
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
          <label htmlFor={reasonId} className="text-sm font-medium">
            Reason
          </label>
          <input
            id={reasonId}
            type="text"
            value={reason}
            required
            aria-describedby={hintId}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Superseded by the repeat campaign"
            className="border-input focus-visible:ring-ring h-9 rounded-md border px-3 text-sm outline-none focus-visible:ring-2"
          />
          <span id={hintId} className="text-muted-foreground text-xs">
            Recorded in the audit trail beside your name.
          </span>
        </div>

        <AlertDialogFooter>
          <AlertDialogCancel disabled={archiving}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={archiving || reason.trim().length === 0}
            // The action closes the dialog by default; archiving is asynchronous and the
            // dialog has to stay up while it runs, so the caller owns `open`.
            onClick={(event) => {
              event.preventDefault();
              onConfirm(reason.trim());
            }}
          >
            {archiving ? 'Archiving…' : `Archive ${count === 1 ? 'run' : 'runs'}`}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
