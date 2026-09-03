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

// In the order `COMPONENT_MEMBERS` fixes (`run_export.py`); an id outside that dict is a 422.
const BUNDLE_COMPONENTS = [
  { id: 'metadata', label: 'Run metadata' },
  { id: 'timeseries', label: 'Time series' },
  { id: 'assays', label: 'Assay results' },
  { id: 'events', label: 'Events' },
  { id: 'phases', label: 'Phases' },
  { id: 'sources', label: 'Original files' },
  { id: 'audit', label: 'Audit trail' },
] as const;

type BundleComponentId = (typeof BUNDLE_COMPONENTS)[number]['id'];

// A bundle streams from live queries over a whole run and outlasts the client's 30s default.
const BUNDLE_TIMEOUT_MS = 120_000;
// One attempt: a retry re-runs the whole server-side build.
const BUNDLE_RETRY = { times: 1 } as const;

// `APIError`'s own message is `API Error: 403 Forbidden`, and the workspace read gate's
// detail is a dict, so the generic extractor would show the status line.
export function exportErrorMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 403) return 'Exporting this run needs access to its workspace.';
    // A non-JSON error body is read as text, so a gateway's HTML page would be shown in full.
    if (error.status >= 500) return 'The server could not build the bundle. Try again shortly.';
  }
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
  workspaceRole: string | undefined;
}

export function ExportBundleDialog({ run, workspaceRole }: ExportBundleDialogProps) {
  // Not `permitsWorkspaceWrite`: the server withholds `audit.jsonl` from a non-admin whether
  // or not enforcement is on (`_is_workspace_admin`, run_export.py).
  const isAdmin = (roleLevel(workspaceRole) ?? -1) >= WORKSPACE_ROLE_LEVEL.admin;
  const offered = BUNDLE_COMPONENTS.filter(({ id }) => id !== 'audit' || isAdmin);

  const [open, setOpen] = useState(false);
  const [excluded, setExcluded] = useState<ReadonlySet<BundleComponentId>>(new Set());
  const [downloading, setDownloading] = useState(false);
  const downloadAbortRef = useRef<AbortController | null>(null);

  // Tracked as the components turned OFF: `offered` depends on the workspace role, which can
  // resolve after mount.
  const included = offered.filter(({ id }) => !excluded.has(id));

  // Dismissing cancels the download: the body read sits outside the request timeout
  // (`client.ts` clears it once headers arrive), so a stalled stream would strand the dialog.
  // Handled here, not on onEscapeKeyDown/onInteractOutside: DialogContent's own close button
  // calls onOpenChange directly.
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
          // One comma-separated value: the route declares `include` as a single string (`runs.py`)
          // and `buildURL` would append it once per array member.
          params: { include: included.map(({ id }) => id).join(',') },
          timeout: BUNDLE_TIMEOUT_MS,
          retry: BUNDLE_RETRY,
          signal: controller.signal,
        }
      );
      // A ZIP always carries an end-of-central-directory record, so an empty blob is corrupt.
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
            <p className="text-xs text-muted-foreground">
              The audit trail travels only for a workspace admin.
            </p>
          )}
        </div>
        <DialogFooter>
          {/* Never disabled: during a download this button is the cancel. */}
          <Button variant="outline" onClick={() => setOpenAndReset(false)}>
            Cancel
          </Button>
          <Button onClick={download} disabled={downloading || included.length === 0}>
            {downloading ? 'Preparing…' : 'Download'}
          </Button>
        </DialogFooter>
        {downloading && (
          <output className="text-sm text-muted-foreground">
            Building the bundle. Large runs take a while.
          </output>
        )}
      </DialogContent>
    </Dialog>
  );
}
