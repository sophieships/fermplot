'use client';

import { IconArchive, IconDots, IconPencil } from '@tabler/icons-react';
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
import { ARCHIVE_DENIED, RENAME_DENIED, runWriteErrorMessage } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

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
  const [menuOpen, setMenuOpen] = useState(false);
  // The menu has two contents, not two surfaces: archiving is a reversible edit, so it is
  // confirmed where it was asked for rather than in a modal that stops the page.
  const [archiving, setArchiving] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [renameOpen, setRenameOpen] = useState(false);
  const [name, setName] = useState(run.name);
  const [description, setDescription] = useState(run.description ?? '');
  const [nameError, setNameError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const canRename = permitsWorkspaceWrite(workspaceRole, 'scientist');
  const canArchive = permitsWorkspaceWrite(workspaceRole, 'admin');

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
    const trimmed = reason.trim();
    if (!trimmed) {
      setReasonError('A reason is required.');
      return;
    }
    setReasonError(null);
    setSubmitting(true);
    try {
      await runsAPI.archive(run.id, trimmed);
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
            // Radix gives menu content `role="menu"`, which this is not once it holds a
            // form; both attributes are declared before the caller's props, so passing
            // them here replaces them.
            role="dialog"
            aria-orientation={undefined}
            aria-label={`Archive run ${run.name}`}
          >
            {/* Keydown stops here: the menu root prevents Tab and feeds every character to
                its typeahead, which would take the Reason field's keystrokes and its only
                route to the buttons below. Escape is a document-level listener, so it
                still closes the menu. */}
            <div
              className="px-3 py-2.5"
              onKeyDown={(event) => event.stopPropagation()}
              data-testid="run-archive-form"
            >
              <p className="text-sm font-medium">Archive run {run.name}?</p>
              <p className="mt-1 text-xs text-muted-foreground">
                It stays in Compare and exports until it is restored. Reason is required.
              </p>
              <Label
                htmlFor="run-archive-reason"
                className="mt-2.5 mb-1 text-xs font-normal text-muted-foreground"
              >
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
                {/* Primary, never destructive: the run is not deleted, and the archive is
                    reversed by a PATCH from the banner on its own page. */}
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
            {/* Absent rather than disabled: a scientist has no route to the admin role from
                here, so a permanently greyed row is chrome that only ever reports a fact
                about someone else's account. Rename stays visible because the role above it
                is one step away and the sentence below says which. */}
            {canArchive && (
              <DropdownMenuItem
                // The menu keeps this content open and swaps it for the form; the default
                // select behaviour would close it.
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
              // Spelled out rather than hung off the disabled item: a disabled menu item
              // takes no pointer events, so neither a tooltip nor a `title` on one ever
              // appears. DropdownMenuLabel rather than a bare <p> so the menu keeps its
              // ARIA shape.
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
    </>
  );
}
