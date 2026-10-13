'use client';

import { IconArchive, IconDots, IconPencil } from '@tabler/icons-react';
import { useQueryClient } from '@tanstack/react-query';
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
import { logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { invalidateRunListings } from '../lib/run-listings';
import { ARCHIVE_DENIED, RENAME_DENIED, runWriteErrorMessage } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';
import { RunStatus } from '@/lib/run-status';

interface RunActionsMenuProps {
  run: RunDetail;
  onRunUpdated: (run: RunDetail) => void;
  onArchived: () => void;
  workspaceRole: string | undefined;
}

export function RunActionsMenu({
  run,
  onRunUpdated,
  onArchived,
  workspaceRole,
}: RunActionsMenuProps) {
  const queryClient = useQueryClient();
  const { scopeKey } = useCurrentUser();
  const [menuOpen, setMenuOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [renameOpen, setRenameOpen] = useState(false);
  const [name, setName] = useState(run.name);
  const [description, setDescription] = useState(run.description ?? '');
  const [nameError, setNameError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const canRename = permitsWorkspaceWrite(workspaceRole, 'scientist');
  const canArchive =
    permitsWorkspaceWrite(workspaceRole, 'admin') && run.status !== RunStatus.ARCHIVED;

  function closeMenu() {
    setMenuOpen(false);
    setArchiving(false);
    setReason('');
    setReasonError(null);
  }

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
      // null, not "": the server echoes what it stored and `""` fails RunDetailSchema's `min(1)`.
      const updated = await runsAPI.update(run.id, {
        name: trimmed,
        description: description.trim() || null,
      });
      onRunUpdated(updated);
      invalidateRunListings(queryClient, scopeKey);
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
    const trimmed = reason.trim();
    if (!trimmed) {
      setReasonError('A reason is required.');
      return;
    }
    setReasonError(null);
    setSubmitting(true);
    try {
      await runsAPI.archive(run.id, trimmed);
      invalidateRunListings(queryClient, scopeKey);
      closeMenu();
      toast.success(`Archived "${run.name}".`);
      onArchived();
    } catch (error) {
      logError(error, { runId: run.id, operation: 'archiveRun' });
      toast.error(runWriteErrorMessage(error, ARCHIVE_DENIED));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <DropdownMenu
        open={menuOpen}
        onOpenChange={(open) => (open ? setMenuOpen(true) : closeMenu())}
      >
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            aria-label="More run actions"
            className="size-8 border p-0"
            data-testid="run-actions-menu"
          >
            <IconDots className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        {archiving ? (
          <DropdownMenuContent
            align="end"
            className="w-[312px] p-0"
            // Radix gives menu content `role="menu"`, wrong once it holds a form; both attributes are
            // declared before the caller's props, so these replace them.
            role="dialog"
            aria-orientation={undefined}
            aria-label={`Archive run ${run.name}`}
          >
            {/* stopPropagation: the Radix menu root prevents Tab and routes every character to its
                typeahead, which would take the Reason field's keystrokes. Escape still closes the
                menu through the document listener. */}
            <div
              className="px-3 py-2.5"
              onKeyDown={(event) => event.stopPropagation()}
              data-testid="run-archive-form"
            >
              <p className="text-sm font-medium">Archive run {run.name}?</p>
              <p className="mt-1 text-xs text-muted-foreground">
                It stays in Compare and exports until it is restored. Reason is required.
              </p>
              <Label htmlFor="run-archive-reason" className="mt-2.5 mb-1 text-xs font-normal text-muted-foreground">
                Reason
              </Label>
              <Input
                id="run-archive-reason"
                autoFocus
                value={reason}
                maxLength={500}
                onChange={(event) => {
                  setReason(event.target.value);
                  if (reasonError) setReasonError(null);
                }}
              />
              {reasonError && <p className="mt-1 text-xs text-destructive">{reasonError}</p>}
              <div className="mt-2.5 flex justify-end gap-1.5">
                <Button variant="ghost" size="sm" onClick={closeMenu} disabled={submitting}>
                  Cancel
                </Button>
                <Button size="sm" onClick={submitArchive} disabled={submitting}>
                  Archive run
                </Button>
              </div>
            </div>
          </DropdownMenuContent>
        ) : (
          <DropdownMenuContent align="end" className="w-[196px]">
            <DropdownMenuItem disabled={!canRename} onSelect={openRename}>
              <IconPencil aria-hidden="true" />
              Rename run
            </DropdownMenuItem>
            {canArchive && (
              <DropdownMenuItem
                // The default select behaviour would close the menu.
                onSelect={(event) => {
                  event.preventDefault();
                  setArchiving(true);
                }}
              >
                <IconArchive aria-hidden="true" />
                Archive run…
              </DropdownMenuItem>
            )}
            {!canRename && (
              // Not hung off the disabled item: a disabled menu item takes no pointer events, so a
              // tooltip or `title` on it never appears.
              <DropdownMenuLabel className="max-w-64 font-normal text-xs text-muted-foreground">
                {RENAME_DENIED}
              </DropdownMenuLabel>
            )}
          </DropdownMenuContent>
        )}
      </DropdownMenu>

      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename run</DialogTitle>
            <DialogDescription className="sr-only">
              Edit this run&apos;s name and description.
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
    </>
  );
}
