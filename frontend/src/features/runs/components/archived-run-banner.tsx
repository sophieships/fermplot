import { IconArchive } from '@tabler/icons-react';
import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import {
  type ChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useRunCommand } from '../hooks/use-run-command';
import { RESTORE_DENIED } from '../lib/run-write';

interface ArchivedRunBannerProps {
  run: RunDetail;
  workspaceRole: string | undefined;
}

export function ArchivedRunBanner({ run, workspaceRole }: ArchivedRunBannerProps) {
  const command = useRunCommand(run.id, RESTORE_DENIED);
  const canRestore = permitsWorkspaceWrite(workspaceRole, 'scientist');
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);

  function openDialog() {
    setReason(null);
    setNote('');
    setReasonError(null);
    command.reset();
    setOpen(true);
  }

  function restore() {
    const value = { change_reason: reason, change_reason_note: note };
    const validation = validateChangeReason(value, { required: true });
    const payload = toRequiredChangeReasonPayload(value);
    if (validation || !payload) {
      setReasonError(validation);
      return;
    }
    setReasonError(null);
    const status = run.has_curated_generation ? 'completed' : 'draft';
    command
      .update({ status, ...payload })
      .then((receipt) => {
        if (!receipt) return;
        setOpen(false);
        toast.success(`Restored "${run.name}" as ${status}.`);
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  return (
    <>
      <Alert
        variant="warning"
        layout="row"
        size="sm"
        className="flex-wrap justify-between"
        data-testid="run-archived-banner"
      >
        <AlertDescription layout="inline">
          <IconArchive className="h-4 w-4 shrink-0" />
          This run is archived. It is hidden from the run list until it is restored.
        </AlertDescription>
        <div className="flex flex-wrap items-center gap-2">
          {!canRestore && <span className="text-xs">{RESTORE_DENIED}</span>}
          {command.error && <span className="text-xs text-destructive">{command.error}</span>}
          <Button
            variant="outline"
            size="sm"
            onClick={openDialog}
            disabled={command.busy || !canRestore}
            title={canRestore ? undefined : RESTORE_DENIED}
          >
            Restore
          </Button>
        </div>
      </Alert>

      <Dialog open={open} onOpenChange={(next) => !command.busy && setOpen(next)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Restore run</DialogTitle>
            <DialogDescription className="sr-only">Restore this archived run.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <ChangeReasonField
              idPrefix="run-restore-reason"
              required
              disabled={command.busy}
              reason={reason}
              note={note}
              error={reasonError}
              onReasonChange={(next) => {
                setReason(next);
                if (reasonError) setReasonError(null);
              }}
              onNoteChange={(next) => {
                setNote(next);
                if (reasonError) setReasonError(null);
              }}
            />
            {command.error && <p className="text-sm text-destructive">{command.error}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)} disabled={command.busy}>
              Cancel
            </Button>
            <Button onClick={restore} disabled={command.busy}>
              Restore run
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
