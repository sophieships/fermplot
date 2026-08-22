'use client';

import { IconDownload } from '@tabler/icons-react';
import { useRef, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { apiClient } from '@/lib/api/client';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { downloadBlob } from '../lib/export';
import { roleLevel, WORKSPACE_ROLE_LEVEL } from '../lib/workspace-role';

/**
 * The bundle components, in the order `COMPONENT_MEMBERS` fixes
 * (`backend/app/services/run_export.py:55-63`). Anything not in that dict is a 422.
 */
const BUNDLE_COMPONENTS = [
  { id: 'metadata', label: 'Run metadata' },
  { id: 'timeseries', label: 'Time series' },
  { id: 'assays', label: 'Assay results' },
  { id: 'events', label: 'Events' },
  { id: 'phases', label: 'Phases' },
  { id: 'sources', label: 'Original files' },
  { id: 'audit', label: 'Audit trail' },
] as const;

/** The wire vocabulary, so an id that would 422 cannot be spelled at all. */
type BundleComponentId = (typeof BUNDLE_COMPONENTS)[number]['id'];

// A bundle streams from live queries over a whole run, so it can legitimately outlast the
// client's 30s default long before anything has gone wrong.
const BUNDLE_TIMEOUT_MS = 120_000;
// One attempt, not the client's default three. A retry re-runs the whole server-side
// build, so three of them is up to six minutes behind an unchanging "Preparing…" — and the
// eventual TimeoutError would still report 120s, misstating the wall time in the log.
const BUNDLE_RETRY = { times: 1 } as const;

/**
 * The sentence a failed export gets.
 *
 * `getApiErrorMessage` falls through to `Error.message` for a body with no string
 * `detail`, and `APIError`'s own message is `API Error: 403 Forbidden` — a status line,
 * not something a user can act on. The 403 here is the workspace read gate
 * (`require_workspace_viewer`), whose detail is a dict for the same reason the run writers'
 * is.
 */
export function exportErrorMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 403) return 'Exporting this run needs access to its workspace.';
    // A non-JSON error body is read as text, so a gateway's HTML page would otherwise be
    // shown to the user in full.
    if (error.status >= 500) return 'The server could not build the bundle. Try again shortly.';
  }
  // Kept apart on purpose: a dropped connection is not a slow build, and telling someone
  // who is offline to select fewer components sends them to fix the wrong thing.
  if (isTimeoutError(error)) {
    return 'The bundle took too long to build. Try exporting fewer components.';
  }
  if (isNetworkError(error)) {
    return 'Could not reach the server. Check your connection and try again.';
  }
  return getApiErrorMessage(error);
}

interface ExportBundleDialogProps {
  run: RunDetail;
  /** The role on the active workspace, or undefined while it is unresolved. */
  workspaceRole: string | undefined;
}

export function ExportBundleDialog({ run, workspaceRole }: ExportBundleDialogProps) {
  // Not `permitsWorkspaceWrite`: the server withholds `audit.jsonl` from a non-admin
  // whether or not enforcement is on (`_is_workspace_admin`, run_export.py:334-343), so the
  // checkbox has to follow the resolved role directly or it would offer a member the
  // bundle will not carry. Courtesy only — the server is what actually withholds it.
  const isAdmin = (roleLevel(workspaceRole) ?? -1) >= WORKSPACE_ROLE_LEVEL.admin;
  const offered = BUNDLE_COMPONENTS.filter(({ id }) => id !== 'audit' || isAdmin);

  const [open, setOpen] = useState(false);
  const [excluded, setExcluded] = useState<ReadonlySet<BundleComponentId>>(new Set());
  const [downloading, setDownloading] = useState(false);
  const downloadAbortRef = useRef<AbortController | null>(null);

  // Tracked as the components the user turned OFF rather than the ones left on, so a
  // component that appears later is checked. `offered` depends on the workspace role, and
  // seeding a selection once at mount left an admin whose role resolved afterwards looking
  // at an unticked Audit trail among six ticked siblings.
  const included = offered.filter(({ id }) => !excluded.has(id));

  /**
   * Every user-initiated open or close. (The success path closes directly, below, because
   * by then there is nothing left to cancel.)
   *
   * Dismissing a running download cancels it. Refusing to close instead would leave a file
   * arriving in Downloads after the dialog was gone; refusing *without* cancelling would be
   * worse still, because the body read sits outside the request timeout
   * (`attemptRequest` clears its timer once headers arrive, `client.ts:238-240`), so a
   * stalled stream would strand the dialog with no way out but a page reload.
   *
   * Handled here rather than on `onEscapeKeyDown`/`onInteractOutside` because
   * `DialogContent` also renders its own close button, which calls `onOpenChange` directly
   * and would sail past both (`components/ui/dialog.tsx:58`).
   *
   * Opening resets the ticks, so unticking everything and cancelling does not come back to
   * a dialog with Download disabled. Done on the transition rather than in an effect, so
   * the first painted frame is already reset.
   */
  function setOpenAndReset(next: boolean) {
    if (!next && downloading) downloadAbortRef.current?.abort();
    if (next) setExcluded(new Set());
    setOpen(next);
  }

  function toggle(id: BundleComponentId, checked: boolean) {
    setExcluded((current) => {
      const next = new Set(current);
      if (checked) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function download() {
    const controller = new AbortController();
    downloadAbortRef.current = controller;
    setDownloading(true);
    try {
      const { blob, filename } = await apiClient.getBlob(
        `/runs/${encodeURIComponent(run.id)}/export`,
        {
          // One comma-separated value, not repeated params: the route declares `include` as
          // a single string (`runs.py:1440-1443`) and `parse_bundle_components` splits it
          // (`run_export.py:200-220`), while `buildURL` would otherwise append `include`
          // once per array member and the first would arrive as an unknown component.
          params: { include: included.map(({ id }) => id).join(',') },
          timeout: BUNDLE_TIMEOUT_MS,
          retry: BUNDLE_RETRY,
          signal: controller.signal,
        }
      );
      // A ZIP always carries an end-of-central-directory record, so nothing legitimate
      // arrives empty. Saving it anyway would put a corrupt archive in Downloads under the
      // server's own filename, and the user would not find out until they opened it.
      if (blob.size === 0) {
        throw new Error('The export came back empty. Try again, or select fewer components.');
      }
      downloadBlob(blob, filename ?? `run-${run.id}.zip`);
      setOpen(false);
    } catch (error) {
      // A cancellation is the user's own doing: neither a toast nor a logged failure.
      if (controller.signal.aborted) return;
      logError(error, { runId: run.id, operation: 'exportRunBundle' });
      toast.error(exportErrorMessage(error));
    } finally {
      if (downloadAbortRef.current === controller) downloadAbortRef.current = null;
      setDownloading(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpenAndReset}>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpenAndReset(true)}
        data-testid="export-bundle-button"
      >
        <IconDownload className="h-4 w-4 mr-2" />
        Export bundle…
      </Button>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Export bundle</DialogTitle>
          <DialogDescription>
            Download a ZIP of everything selected for &ldquo;{run.name}&rdquo;.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3">
          {offered.map(({ id, label }) => (
            <div key={id} className="flex items-center gap-2">
              <Checkbox
                id={`bundle-${id}`}
                checked={!excluded.has(id)}
                onCheckedChange={(checked) => toggle(id, checked === true)}
              />
              <Label htmlFor={`bundle-${id}`}>{label}</Label>
            </div>
          ))}
          {included.length === 0 && (
            <p className="text-xs text-muted-foreground">
              Select at least one component to export.
            </p>
          )}
          {!isAdmin && (
            // Said rather than silently omitted: the bundle arrives without audit.jsonl
            // either way, and a missing checkbox explains nothing.
            <p className="text-xs text-muted-foreground">
              The audit trail travels only for a workspace admin.
            </p>
          )}
        </div>
        <DialogFooter>
          {/* Never disabled: while a download runs this button IS the cancel. */}
          <Button variant="outline" onClick={() => setOpenAndReset(false)}>
            Cancel
          </Button>
          <Button onClick={download} disabled={downloading || included.length === 0}>
            {downloading ? 'Preparing…' : 'Download'}
          </Button>
        </DialogFooter>
        {downloading && (
          // Indeterminate on purpose: the response streams, so there is no total to
          // measure a percentage against.
          <output className="text-sm text-muted-foreground">
            Building the bundle. Large runs take a while.
          </output>
        )}
      </DialogContent>
    </Dialog>
  );
}
