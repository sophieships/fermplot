'use client';

import { IconDots } from '@tabler/icons-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

const RENAME_DENIED = 'Renaming a run needs the scientist role in this workspace.';
const ARCHIVE_DENIED = 'Archiving a run needs the admin role in this workspace.';

/**
 * The sentence a failed run write gets.
 *
 * A 403 on these two routes has one source, `require_workspace_role`
 * (`backend/app/core/authorization.py:70-76`), whose detail is the dict
 * `{"code": "workspace_permission_denied"}` — not a sentence any generic extractor can
 * render. Everything else the shared helper already handles.
 */
export function runWriteErrorMessage(error: unknown, permissionDenied: string): string {
  if (isAPIError(error) && error.status === 403) return permissionDenied;
  return getApiErrorMessage(error);
}

interface RunActionsMenuProps {
  run: RunDetail;
  /** Called with the server's run after a successful rename. */
  onRunUpdated: (run: RunDetail) => void;
  /** Called after a successful archive, once the run is no longer worth showing. */
  onArchived: () => void;
  /** The role on the active workspace, or undefined while it is unresolved. */
  workspaceRole: string | undefined;
}

export function RunActionsMenu({
  run,
  onRunUpdated,
  onArchived,
  workspaceRole,
}: RunActionsMenuProps) {
  const [renameOpen, setRenameOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [name, setName] = useState(run.name);
  const [description, setDescription] = useState(run.description ?? '');
  const [nameError, setNameError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const canRename = permitsWorkspaceWrite(workspaceRole, 'scientist');
  const canArchive = permitsWorkspaceWrite(workspaceRole, 'admin');

  function openRename() {
    setName(run.name);
    setDescription(run.description ?? '');
    setNameError(null);
    setRenameOpen(true);
  }

  async function submitRename() {
    const trimmed = name.trim();
    if (!trimmed) {
      setNameError('Name must not be blank.');
      return;
    }
    setNameError(null);
    setSubmitting(true);
    try {
      // An empty description clears the field, and the server is told so with null: it
      // echoes back what it stored, and `""` would fail RunDetailSchema's `min(1)`.
      const updated = await runsAPI.update(run.id, {
        name: trimmed,
        description: description.trim() || null,
      });
      onRunUpdated(updated);
      setRenameOpen(false);
      toast.success(`Renamed to "${updated.name}".`);
    } catch (error) {
      logError(error, { runId: run.id, operation: 'renameRun' });
      toast.error(runWriteErrorMessage(error, RENAME_DENIED));
    } finally {
      setSubmitting(false);
    }
  }

  async function submitArchive() {
    setSubmitting(true);
    try {
      await runsAPI.archive(run.id);
      setArchiveOpen(false);
      toast.success(`Archived "${run.name}".`);
      onArchived();
    } catch (error) {
      logError(error, { runId: run.id, operation: 'archiveRun' });
      toast.error(runWriteErrorMessage(error, ARCHIVE_DENIED));
    } finally {
      setSubmitting(false);
    }
  }

  const deniedReasons = [
    ...(canRename ? [] : [RENAME_DENIED]),
    ...(canArchive ? [] : [ARCHIVE_DENIED]),
  ];

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            aria-label="Run actions"
            data-testid="run-actions-menu"
          >
            <IconDots className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem disabled={!canRename} onSelect={openRename}>
            Rename…
          </DropdownMenuItem>
          <DropdownMenuItem disabled={!canArchive} onSelect={() => setArchiveOpen(true)}>
            Archive…
          </DropdownMenuItem>
          {/* Spelled out rather than hung off the disabled items: a disabled menu item takes
              no pointer events, so neither a tooltip nor a `title` on one ever appears, and
              the block would carry no explanation at all. DropdownMenuLabel rather than a
              bare <p> so the menu keeps its ARIA shape. */}
          {deniedReasons.map((reason) => (
            <DropdownMenuLabel
              key={reason}
              className="max-w-64 font-normal text-xs text-muted-foreground"
            >
              {reason}
            </DropdownMenuLabel>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename run</DialogTitle>
            <DialogDescription>
              The new name and description replace what this run carries now.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <div className="grid gap-2">
              <Label htmlFor="run-rename-name">Name</Label>
              <Input
                id="run-rename-name"
                value={name}
                maxLength={255}
                onChange={(event) => {
                  setName(event.target.value);
                  if (nameError) setNameError(null);
                }}
              />
              {nameError && <p className="text-sm text-destructive">{nameError}</p>}
            </div>
            <div className="grid gap-2">
              <Label htmlFor="run-rename-description">Description</Label>
              <Input
                id="run-rename-description"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRenameOpen(false)} disabled={submitting}>
              Cancel
            </Button>
            <Button onClick={submitRename} disabled={submitting}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={archiveOpen} onOpenChange={setArchiveOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Archive run</DialogTitle>
            <DialogDescription>
              &ldquo;{run.name}&rdquo; leaves the run list. Nothing is deleted — filter the list by
              the archived status to find it again and restore it.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setArchiveOpen(false)} disabled={submitting}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={submitArchive} disabled={submitting}>
              Archive run
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
