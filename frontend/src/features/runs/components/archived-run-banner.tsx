'use client';

import { IconArchive } from '@tabler/icons-react';
import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { invalidateRunListings } from '../lib/run-listings';
import { RESTORE_DENIED, runWriteErrorMessage } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

interface ArchivedRunBannerProps {
  run: RunDetail;
  onRestored: (run: RunDetail) => void;
  workspaceRole: string | undefined;
}

// `archived` is not a status the PATCH route accepts (`backend/app/schemas/runs.py`), and
// `archive_run` overwrites `status` in place, so there is no previous value to restore;
// `completed` is a choice.
export function ArchivedRunBanner({ run, onRestored, workspaceRole }: ArchivedRunBannerProps) {
  const queryClient = useQueryClient();
  const { scopeKey } = useCurrentUser();
  const [restoring, setRestoring] = useState(false);
  const canRestore = permitsWorkspaceWrite(workspaceRole, 'scientist');

  async function restore() {
    setRestoring(true);
    try {
      const updated = await runsAPI.update(run.id, { status: 'completed' });
      onRestored(updated);
      invalidateRunListings(queryClient, scopeKey);
      toast.success(`Restored "${updated.name}" as completed.`);
    } catch (error) {
      logError(error, { runId: run.id, operation: 'restoreRun' });
      toast.error(runWriteErrorMessage(error, RESTORE_DENIED));
    } finally {
      setRestoring(false);
    }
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
        <Button
          variant="outline"
          size="sm"
          onClick={restore}
          disabled={restoring || !canRestore}
          title={canRestore ? undefined : RESTORE_DENIED}
        >
          Restore as completed
        </Button>
      </div>
    </Alert>
  );
}
