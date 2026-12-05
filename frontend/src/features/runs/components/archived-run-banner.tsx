'use client';

import { IconArchive } from '@tabler/icons-react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useRunCommand } from '../hooks/use-run-command';
import { RESTORE_DENIED } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

interface ArchivedRunBannerProps {
  run: RunDetail;
  workspaceRole: string | undefined;
}

export function ArchivedRunBanner({ run, workspaceRole }: ArchivedRunBannerProps) {
  const command = useRunCommand(run.id, RESTORE_DENIED);
  const canRestore = permitsWorkspaceWrite(workspaceRole, 'scientist');

  function restore() {
    const status = run.has_curated_generation ? 'completed' : 'draft';
    command
      .update({ status })
      .then((receipt) => {
        if (receipt) toast.success(`Restored "${run.name}" as ${status}.`);
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  return (
    <Alert
      variant="warning"
      layout="row"
      size="sm"
      className="flex-wrap justify-between"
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
          Restore
        </Button>
      </div>
    </Alert>
  );
}
