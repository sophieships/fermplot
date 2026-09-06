'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  experimentActionsAPI,
  type ExperimentExportParams,
} from '@/lib/api/endpoints/experiment-actions';
import type { CompletionSnapshotDetail } from '@/lib/validation/experiment-actions.schema';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useCurrentUser } from '@/providers/auth-provider';
import { downloadBlob } from '@/features/runs/lib/export';
import { isAPIError } from '@/lib/api/errors';
import { designSelectClass, plannedUnitLabel } from '../lib/design-utils';
import { StudyUnitSelection } from './study-unit-selection';
import { DesignPageNav, DesignUnavailable } from './design-controls';

function ExportSession({
  experimentId,
  snapshot,
}: {
  experimentId: string;
  snapshot?: CompletionSnapshotDetail;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const capabilities = useSessionCapabilities();
  const allowed = capabilities.can('experiments.export');
  const [open, setOpen] = useState(false),
    [denied, setDenied] = useState(false),
    [busy, setBusy] = useState(false);
  const [selection, setSelection] = useState<'page' | 'explicit'>('page'),
    [format, setFormat] = useState<'json' | 'csv'>('json');
  const [limit, setLimit] = useState(50),
    [page, setPage] = useState('1'),
    [includeRetired, setIncludeRetired] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]),
    [unitOffset, setUnitOffset] = useState(0);
  const [error, setError] = useState<string | null>(null),
    [message, setMessage] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null),
    mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);
  const revoke = useCallback(() => {
    setDenied(true);
    setSelectedIds([]);
    setMessage(null);
    setError(null);
  }, []);
  function dismiss() {
    controller.current?.abort();
    setBusy(false);
    setOpen(false);
    setError(null);
    setMessage(null);
  }
  async function download() {
    if (!allowed || busy) return;
    const pageNumber = Number(page);
    if (
      selection === 'page' &&
      (!Number.isSafeInteger(pageNumber) || pageNumber < 1 || (pageNumber - 1) * limit > 2147483647)
    ) {
      setError('Enter a valid page number.');
      return;
    }
    if (selection === 'explicit' && (!selectedIds.length || selectedIds.length > 200)) {
      setError('Choose 1 to 200 units explicitly.');
      return;
    }
    const params: ExperimentExportParams = {
      include_retired: includeRetired,
      ...(snapshot ? { completion_snapshot_id: snapshot.id } : {}),
      ...(selection === 'explicit'
        ? { unit_ids: [...selectedIds].sort(), offset: 0 }
        : { limit, offset: (pageNumber - 1) * limit }),
    };
    setBusy(true);
    setError(null);
    setMessage(null);
    const request = new AbortController();
    controller.current = request;
    try {
      if (format === 'json') {
        const manifest = await experimentActionsAPI.export(experimentId, params, {
          signal: request.signal,
        });
        if (!mounted.current || request.signal.aborted) return;
        downloadBlob(
          new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' }),
          `experiment-${experimentId}${snapshot ? `-completion-${snapshot.id}` : ''}.json`
        );
        setMessage(
          `Downloaded ${manifest.selection.selected_units} of ${manifest.selection.total_units} units from revision ${manifest.source.record_revision}.${manifest.selection.has_more ? ' More units remain outside this selection.' : ''}`
        );
      } else {
        const file = await experimentActionsAPI.exportCsv(experimentId, params, {
          signal: request.signal,
        });
        if (!mounted.current || request.signal.aborted) return;
        if (!file.blob.size) throw new Error('The export was empty.');
        downloadBlob(file.blob, file.filename ?? `experiment-${experimentId}.csv`);
        setMessage(
          'CSV downloaded. The file records its exact unit selection and source revisions.'
        );
      }
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return;
      if (isAPIError(failure) && [401, 403, 404].includes(failure.status)) {
        revoke();
        void client.resetQueries({ queryKey: ['experiment', scopeKey, experimentId] });
      } else
        setError(
          isAPIError(failure) && failure.status === 413
            ? 'This export exceeds the size limit. Choose fewer units.'
            : 'Could not download the selected design. Review your selection and try again.'
        );
    } finally {
      if (mounted.current && !request.signal.aborted) setBusy(false);
    }
  }
  const frozenUnits =
    snapshot?.context.design_units.filter((unit) => includeRetired || !unit.retired_at) ?? [];
  if (denied) return <DesignUnavailable />;
  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!allowed}
        onClick={() => setOpen(true)}
      >
        {snapshot ? 'Export retained design' : 'Export design'}
      </Button>
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{snapshot ? 'Export retained design' : 'Export study design'}</DialogTitle>
            <DialogDescription>
              {snapshot
                ? `Export the design recorded at completion revision ${snapshot.record_revision}.`
                : 'Choose a page of planned units or select individual units. Each file records your selection and the study revision.'}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void download();
            }}
          >
            <fieldset disabled={busy} className="space-y-4">
              <div className="space-y-1">
                <Label htmlFor={`design-export-format-${snapshot?.id ?? 'current'}`}>
                  File format
                </Label>
                <select
                  id={`design-export-format-${snapshot?.id ?? 'current'}`}
                  className={designSelectClass}
                  value={format}
                  onChange={(event) => setFormat(event.target.value as 'json' | 'csv')}
                >
                  <option value="json">JSON · full selected design and provenance</option>
                  <option value="csv">CSV · typed conditions and unit context</option>
                </select>
              </div>
              <fieldset className="space-y-2">
                <legend className="mb-2 text-sm font-medium">Unit selection</legend>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="design-export-selection"
                    checked={selection === 'page'}
                    onChange={() => setSelection('page')}
                  />
                  A page of units
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="design-export-selection"
                    checked={selection === 'explicit'}
                    onChange={() => setSelection('explicit')}
                  />
                  Choose units explicitly (maximum 200)
                </label>
              </fieldset>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={includeRetired}
                  onChange={(event) => {
                    setIncludeRetired(event.target.checked);
                    setSelectedIds([]);
                    setUnitOffset(0);
                  }}
                />
                Include retired units
              </label>
              {selection === 'page' ? (
                <>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <Label htmlFor="design-export-limit">Units per page</Label>
                      <select
                        id="design-export-limit"
                        className={designSelectClass}
                        value={limit}
                        onChange={(event) => setLimit(Number(event.target.value))}
                      >
                        {[20, 50, 100, 200].map((size) => (
                          <option key={size} value={size}>
                            {size}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor="design-export-page">Page number</Label>
                      <Input
                        id="design-export-page"
                        type="number"
                        min={1}
                        step={1}
                        required
                        value={page}
                        onChange={(event) => setPage(event.target.value)}
                      />
                    </div>
                  </div>
                  <p className="text-muted-foreground text-sm">
                    Downloads up to {limit} units on page {page || '—'}. Additional study units stay
                    outside this selection.
                  </p>
                </>
              ) : snapshot ? (
                <section aria-label="Select retained units" className="space-y-3">
                  <p className="text-muted-foreground text-xs">
                    {selectedIds.length} selected · names and roles retained at completion
                  </p>
                  <ul className="divide-y rounded-md border">
                    {frozenUnits.slice(unitOffset, unitOffset + 20).map((unit) => (
                      <li key={unit.id}>
                        <label className="flex items-start gap-2 p-3 text-sm">
                          <input
                            type="checkbox"
                            checked={selectedIds.includes(unit.id)}
                            disabled={!selectedIds.includes(unit.id) && selectedIds.length >= 200}
                            onChange={(event) =>
                              setSelectedIds(
                                event.target.checked
                                  ? [...selectedIds, unit.id]
                                  : selectedIds.filter((id) => id !== unit.id)
                              )
                            }
                          />
                          <span className="break-words">
                            {plannedUnitLabel(unit)} · {unit.sample_role}
                            {unit.retired_at ? ' · Retired' : ''}
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                  <DesignPageNav
                    offset={unitOffset}
                    total={frozenUnits.length}
                    disabled={busy}
                    label="Retained export unit pages"
                    onChange={setUnitOffset}
                  />
                </section>
              ) : (
                <StudyUnitSelection
                  key={String(includeRetired)}
                  experimentId={experimentId}
                  selectedIds={selectedIds}
                  includeRetired={includeRetired}
                  limit={200}
                  disabled={busy}
                  onChange={setSelectedIds}
                  onDenied={revoke}
                />
              )}
            </fieldset>
            {error && (
              <p role="alert" className="text-destructive text-sm">
                {error}
              </p>
            )}
            {message && (
              <p role="status" className="text-success text-sm">
                {message}
              </p>
            )}
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={dismiss}>
                Close
              </Button>
              <Button type="submit" disabled={busy || !allowed}>
                {busy ? 'Preparing download…' : `Download ${format.toUpperCase()}`}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
export function ExperimentDesignExport({
  experimentId,
  snapshot,
}: {
  experimentId: string;
  snapshot?: CompletionSnapshotDetail;
}) {
  const { scopeKey, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  if (isSwitching || !capabilities.retains('experiments.export')) return null;
  return (
    <ExportSession
      key={`${scopeKey}:${experimentId}:${snapshot?.id ?? 'current'}`}
      experimentId={experimentId}
      snapshot={snapshot}
    />
  );
}
