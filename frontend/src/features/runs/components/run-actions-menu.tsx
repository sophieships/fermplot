import {
  IconArchive,
  IconDna,
  IconDots,
  IconFlask,
  IconListDetails,
  IconPencil,
  IconRepeat,
  IconRulerMeasure,
  IconTestPipe,
  IconWind,
} from '@tabler/icons-react';
import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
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
import type { RunDetail } from '@/lib/api/endpoints/runs';
import {
  type ChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage } from '@/lib/error-utils';
import { RunStatus } from '@/lib/run-status';
import { toast } from '@/lib/toast';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useRunCommand } from '../hooks/use-run-command';
import {
  ARCHIVE_DENIED,
  CALIBRATIONS_DENIED,
  GAS_SOURCE_DENIED,
  ORGANISM_DENIED,
  RENAME_DENIED,
  SOLUTIONS_DENIED,
  VOLUME_DENIED,
} from '../lib/run-write';
import { RunCalibrationsDialog } from './run-calibrations-dialog';
import { RunFactDialog } from './run-fact-dialog';
import { RunOpeningAmountsDialog } from './run-opening-amounts-dialog';
import { RunOrganismDialog } from './run-organism-dialog';
import { RunSolutionsDialog } from './run-solutions-dialog';
import { RunVolumeDialog } from './run-volume-dialog';

const RunGasSourceDialog = dynamic(
  () => import('./run-gas-source-dialog').then((module) => module.RunGasSourceDialog),
  { loading: () => <></> }
);

interface RunActionsMenuProps {
  run: RunDetail;
  onArchived: () => void;
  workspaceRole: string | undefined;
}

export function RunActionsMenu({ run, onArchived, workspaceRole }: RunActionsMenuProps) {
  const rename = useRunCommand(run.id, RENAME_DENIED);
  const archive = useRunCommand(run.id, ARCHIVE_DENIED);
  const [menuOpen, setMenuOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [archiveReason, setArchiveReason] = useState<ChangeReason | null>(null);
  const [archiveNote, setArchiveNote] = useState('');
  const [archiveReasonError, setArchiveReasonError] = useState<string | null>(null);
  const [renameOpen, setRenameOpen] = useState(false);
  const [modeOpen, setModeOpen] = useState(false);
  const [organismOpen, setOrganismOpen] = useState(false);
  const [solutionsOpen, setSolutionsOpen] = useState(false);
  const [calibrationsOpen, setCalibrationsOpen] = useState(false);
  const [openingAmountsOpen, setOpeningAmountsOpen] = useState(false);
  const [gasOpen, setGasOpen] = useState(false);
  const [volumeOpen, setVolumeOpen] = useState(false);
  const [name, setName] = useState(run.name);
  const [description, setDescription] = useState(run.description ?? '');
  const [nameError, setNameError] = useState<string | null>(null);
  const [renameReason, setRenameReason] = useState<ChangeReason | null>(null);
  const [renameNote, setRenameNote] = useState('');
  const [renameReasonError, setRenameReasonError] = useState<string | null>(null);
  const submitting = rename.busy || archive.busy;

  const canRename = permitsWorkspaceWrite(workspaceRole, 'scientist');
  const canArchive =
    permitsWorkspaceWrite(workspaceRole, 'admin') && run.status !== RunStatus.ARCHIVED;

  function closeMenu() {
    setMenuOpen(false);
    setArchiving(false);
    setArchiveReason(null);
    setArchiveNote('');
    setArchiveReasonError(null);
    archive.reset();
  }

  function openRename() {
    setName(run.name);
    setDescription(run.description ?? '');
    setNameError(null);
    setRenameReason(null);
    setRenameNote('');
    setRenameReasonError(null);
    rename.reset();
    setRenameOpen(true);
  }

  function submitRename() {
    const trimmed = name.trim();
    if (!trimmed) {
      setNameError('Name must not be blank.');
      return;
    }
    const reasonValue = { change_reason: renameReason, change_reason_note: renameNote };
    const reasonValidation = validateChangeReason(reasonValue, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(reasonValue);
    if (reasonValidation || !reasonPayload) {
      setRenameReasonError(reasonValidation);
      return;
    }
    setNameError(null);
    setRenameReasonError(null);
    // null, not "": the server stores "" as an empty description, not as none.
    rename
      .update({ name: trimmed, description: description.trim() || null, ...reasonPayload })
      .then((receipt) => {
        if (!receipt) return;
        setRenameOpen(false);
        toast.success(`Renamed to "${trimmed}".`);
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  function submitArchive() {
    const reasonValue = { change_reason: archiveReason, change_reason_note: archiveNote };
    const reasonValidation = validateChangeReason(reasonValue, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(reasonValue);
    if (reasonValidation || !reasonPayload) {
      setArchiveReasonError(reasonValidation);
      return;
    }
    setArchiveReasonError(null);
    archive
      .archive(reasonPayload, reasonPayload.change_reason_note)
      .then((receipt) => {
        if (!receipt) return;
        closeMenu();
        toast.success(`Archived "${run.name}".`);
        onArchived();
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  return (
    <>
      <DropdownMenu
        open={menuOpen}
        onOpenChange={(open) => (open ? setMenuOpen(true) : closeMenu())}
      >
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            aria-label="More run actions"
            className="size-8"
            data-testid="run-actions-menu"
          >
            <IconDots className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        {archiving ? (
          <DropdownMenuContent
            align="end"
            className="w-[312px]"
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
                It stays in Compare and exports until it is restored. Seed links remain visible.
              </p>
              <ChangeReasonField
                className="mt-2.5"
                idPrefix="run-archive-reason"
                required
                disabled={submitting}
                reason={archiveReason}
                note={archiveNote}
                error={archiveReasonError}
                onReasonChange={(next) => {
                  setArchiveReason(next);
                  if (archiveReasonError) setArchiveReasonError(null);
                }}
                onNoteChange={(next) => {
                  setArchiveNote(next);
                  if (archiveReasonError) setArchiveReasonError(null);
                }}
              />
              {archive.error && <p className="mt-1 text-xs text-destructive">{archive.error}</p>}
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
            <DropdownMenuItem disabled={!canRename} onSelect={() => setOrganismOpen(true)}>
              <IconDna aria-hidden="true" />
              Set organism
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!canRename} onSelect={() => setModeOpen(true)}>
              <IconRepeat aria-hidden="true" />
              Set operation mode
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!canRename} onSelect={() => setVolumeOpen(true)}>
              <IconFlask aria-hidden="true" />
              Volume source
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!canRename} onSelect={() => setGasOpen(true)}>
              <IconWind aria-hidden="true" />
              Gas source
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!canRename} onSelect={() => setSolutionsOpen(true)}>
              <IconTestPipe aria-hidden="true" />
              Solutions
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!canRename} onSelect={() => setCalibrationsOpen(true)}>
              <IconRulerMeasure aria-hidden="true" />
              Calibrations
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setOpeningAmountsOpen(true)}>
              <IconListDetails aria-hidden="true" />
              Opening amounts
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
              <>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {RENAME_DENIED}
                </DropdownMenuLabel>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {ORGANISM_DENIED}
                </DropdownMenuLabel>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {VOLUME_DENIED}
                </DropdownMenuLabel>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {GAS_SOURCE_DENIED}
                </DropdownMenuLabel>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {SOLUTIONS_DENIED}
                </DropdownMenuLabel>
                <DropdownMenuLabel variant="muted" className="max-w-64">
                  {CALIBRATIONS_DENIED}
                </DropdownMenuLabel>
              </>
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
            <ChangeReasonField
              idPrefix="run-rename-reason"
              required
              disabled={submitting}
              reason={renameReason}
              note={renameNote}
              error={renameReasonError}
              onReasonChange={(next) => {
                setRenameReason(next);
                if (renameReasonError) setRenameReasonError(null);
              }}
              onNoteChange={(next) => {
                setRenameNote(next);
                if (renameReasonError) setRenameReasonError(null);
              }}
            />
            {rename.error && <p className="text-sm text-destructive">{rename.error}</p>}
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

      {modeOpen && (
        <RunFactDialog
          runId={run.id}
          dataRevision={run.data_revision}
          code={run.operation_mode ?? ''}
          onClose={() => setModeOpen(false)}
        />
      )}
      <RunOrganismDialog run={run} open={organismOpen} onOpenChange={setOrganismOpen} />
      {gasOpen && <RunGasSourceDialog run={run} onClose={() => setGasOpen(false)} />}
      <RunVolumeDialog runId={run.id} open={volumeOpen} onOpenChange={setVolumeOpen} />
      <RunSolutionsDialog runId={run.id} open={solutionsOpen} onOpenChange={setSolutionsOpen} />
      <RunCalibrationsDialog run={run} open={calibrationsOpen} onOpenChange={setCalibrationsOpen} />
      {openingAmountsOpen && (
        <RunOpeningAmountsDialog
          runId={run.id}
          canEdit={canRename && run.status !== RunStatus.ARCHIVED}
          onClose={() => setOpeningAmountsOpen(false)}
        />
      )}
    </>
  );
}
