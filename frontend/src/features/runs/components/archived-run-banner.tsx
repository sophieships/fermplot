'use client';

import { IconArchive } from '@tabler/icons-react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { useRunCommand } from '../hooks/use-run-command';
import { RESTORE_DENIED } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

interface ArchivedRunBannerProps {
  run: RunDetail;
  workspaceRole: string | undefined;
}

// `archived` is not a status the PATCH route accepts (`backend/app/schemas/runs.py`), and
// `archive_run` overwrites `status` in place, so there is no previous value to restore;
// `completed` is a choice.
export function ArchivedRunBanner({ run, workspaceRole }: ArchivedRunBannerProps) {
  const command = useRunCommand(run.id, RESTORE_DENIED);
  const canRestore = permitsWorkspaceWrite(workspaceRole, 'scientist');

  async function restore() {
    const receipt = await command.update({ status: 'completed' });
    if (receipt) toast.success(`Restored "${run.name}" as completed.`);
  }

  return (
    <Alert
      variant="warning"
      className="flex flex-wrap items-center justify-between gap-3 p-3"
      data-testid="run-archived-banner"
    >
      <AlertDescription className="flex items-center gap-2">
        <IconArchive className="h-4 w-4 shrink-0" />
        This run is archived. It is hidden from the run list until it is restored.
      </AlertDescription>
      <div className="flex flex-wrap items-center gap-2">
        {!canRestore && <span className="text-xs">{RESTORE_DENIED}</span>}
        {command.error && <span className="text-xs text-destructive">{command.error}</span>}
        <Button
          variant="outline"
          size="sm"
          onClick={restore}
          disabled={command.busy || !canRestore}
          title={canRestore ? undefined : RESTORE_DENIED}
        >
          Restore as completed
        </Button>
      </div>
    </Alert>
  );
}
