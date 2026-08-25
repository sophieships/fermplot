'use client';

import { IconArchive } from '@tabler/icons-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { RESTORE_DENIED, runWriteErrorMessage } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

interface ArchivedRunBannerProps {
  run: RunDetail;
  /** Called with the server's run once it is no longer archived. */
  onRestored: (run: RunDetail) => void;
  /** The role on the active workspace, or undefined while it is unresolved. */
  workspaceRole: string | undefined;
}

/**
 * The only route back out of the archive.
 *
 * Restoring is an ordinary PATCH — `archived` is not a status the PATCH route accepts
 * (`backend/app/schemas/runs.py:33-38`), so the run has to be returned to a live one, and
 * the client picks which. `archive_run` overwrites `status` in place (`runs.py:1291`) and
 * the previous value survives only in the audit `before` payload, so there is nothing to
 * restore it to; `completed` is a choice, not a recovery. The button says so rather than
 * letting the user discover it from the badge afterwards.
 */
export function ArchivedRunBanner({ run, onRestored, workspaceRole }: ArchivedRunBannerProps) {
  const [restoring, setRestoring] = useState(false);
  const canRestore = permitsWorkspaceWrite(workspaceRole, 'scientist');

  async function restore() {
    setRestoring(true);
    try {
      const updated = await runsAPI.update(run.id, { status: 'completed' });
      onRestored(updated);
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
