'use client';

import { IconDownload } from '@tabler/icons-react';
import { useState } from 'react';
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

// A bundle streams from live queries over a whole run, so it can legitimately outlast the
// client's 30s default long before anything has gone wrong.
const BUNDLE_TIMEOUT_MS = 120_000;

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
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    () => new Set(offered.map(({ id }) => id))
  );
  const [downloading, setDownloading] = useState(false);

  function toggle(id: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function download() {
    setDownloading(true);
    try {
      const { blob, filename } = await apiClient.getBlob(
        `/runs/${encodeURIComponent(run.id)}/export`,
        {
          // One comma-separated value, not repeated params: the route reads a single
          // string and splits it (`runs.py:1440-1443`), while `buildURL` would otherwise
          // append `include` once per array member.
          params: {
            include: offered
              .map(({ id }) => id)
              .filter((id) => selected.has(id))
              .join(','),
          },
          timeout: BUNDLE_TIMEOUT_MS,
        }
      );
      downloadBlob(blob, filename ?? `run-${run.id}.zip`);
      setOpen(false);
    } catch (error) {
      logError(error, { runId: run.id, operation: 'exportRunBundle' });
      toast.error(getApiErrorMessage(error));
    } finally {
      setDownloading(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpen(true)}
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
                checked={selected.has(id)}
                onCheckedChange={(checked) => toggle(id, checked === true)}
              />
              <Label htmlFor={`bundle-${id}`}>{label}</Label>
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)} disabled={downloading}>
            Cancel
          </Button>
          <Button onClick={download} disabled={downloading || selected.size === 0}>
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
