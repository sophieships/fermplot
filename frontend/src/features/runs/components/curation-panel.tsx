'use client';

import { IconDeviceFloppy, IconRotate, IconShieldExclamation } from '@tabler/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { curationAPI } from '@/lib/api/endpoints/curation';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import type {
  CurationAction,
  CurationMutationResponse,
} from '@/lib/validation/curation.schema';

type CurationMode = 'mark_invalid' | 'mark_suspect' | 'restore_quality' | 'add_deviation_note';

interface CurationPanelProps {
  runId: string;
  onRunDataChanged: (dataRevision?: DataRevision) => void;
}

function mutationRevision(
  response: CurationMutationResponse,
  runId: string
): DataRevision | undefined {
  return response.run_data_revisions?.find((entry) => entry.run_id === runId)?.data_revision;
}

function splitMeasurementIds(value: string): string[] {
  return value
    .split(/[,\s]+/)
    .map((id) => id.trim())
    .filter(Boolean);
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleString();
}

function actionLabel(actionType: string): string {
  return actionType.replaceAll('_', ' ');
}

interface ReverseActionDialogProps {
  action: CurationAction;
  disabled: boolean;
  onReverse: (actionId: string, reason: string) => Promise<boolean>;
}

function ReverseActionDialog({ action, disabled, onReverse }: ReverseActionDialogProps) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);

  async function submitReverse() {
    const trimmedReason = reason.trim();
    if (trimmedReason.length < 3) {
      setReasonError('Reason must be at least 3 characters.');
      return;
    }
    setReasonError(null);
    const reversed = await onReverse(action.id, trimmedReason);
    if (reversed) {
      setOpen(false);
      setReason('');
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          aria-label={`Reverse ${actionLabel(action.action_type)}`}
        >
          <IconRotate className="size-4" />
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Reverse Curation Action</DialogTitle>
          <DialogDescription className="sr-only">
            Reverse a recorded curation action.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 text-sm">
          <div className="grid gap-1">
            <span className="text-muted-foreground">Action ID</span>
            <span className="break-all font-mono">{action.id}</span>
          </div>
          <div className="grid gap-1">
            <span className="text-muted-foreground">Action type</span>
            <span>{actionLabel(action.action_type)}</span>
          </div>
          <div className="grid gap-1">
            <span className="text-muted-foreground">Created</span>
            <span>{formatTimestamp(action.created_at)}</span>
          </div>
          <div className="grid gap-1">
            <span className="text-muted-foreground">Original reason</span>
            <span>{action.reason || '--'}</span>
          </div>
          <div className="grid gap-2">
            <Label htmlFor={`reverse-reason-${action.id}`}>Reason</Label>
            <Input
              id={`reverse-reason-${action.id}`}
              value={reason}
              onChange={(event) => {
                setReason(event.target.value);
                if (reasonError) setReasonError(null);
              }}
            />
            {reasonError && <p className="text-sm text-destructive">{reasonError}</p>}
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={submitReverse} disabled={disabled}>
            Reverse action
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function CurationPanel({ runId, onRunDataChanged }: CurationPanelProps) {
  const [actions, setActions] = useState<CurationAction[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [mode, setMode] = useState<CurationMode>('mark_suspect');
  const [measurementIds, setMeasurementIds] = useState('');
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  const [editMeasurementId, setEditMeasurementId] = useState('');
  const [editReason, setEditReason] = useState('');
  const [editValue, setEditValue] = useState('');
  const [editOpen, setEditOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const response = await curationAPI.listRunActions(runId);
      setActions(response.actions);
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : 'Failed to load curation actions';
      setError(errorMessage);
      throw new Error(errorMessage);
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void load().catch((loadError: unknown) => setError(getApiErrorMessage(loadError)));
  }, [load]);

  const finishMutation = useCallback(
    async (successMessage: string, dataRevision?: DataRevision) => {
      setMessage(successMessage);
      setMeasurementIds('');
      setReason('');
      setNote('');
      try {
        await load();
        if (dataRevision) onRunDataChanged(dataRevision);
      } catch {
        setError('Data may be stale; please refresh.');
      }
    },
    [load, onRunDataChanged]
  );

  async function submitSelectionAction() {
    const ids = splitMeasurementIds(measurementIds);
    if (ids.length === 0 || (mode !== 'add_deviation_note' && !reason.trim())) {
      setError('Measurement IDs and reason are required.');
      return;
    }
    if (mode === 'add_deviation_note' && !note.trim()) {
      setError('Note is required.');
      return;
    }

    try {
      setSubmitting(true);
      setError(null);
      const payload = { measurement_ids: ids, reason: reason.trim() };
      let result: CurationMutationResponse | null = null;
      if (mode === 'mark_invalid') {
        result = await curationAPI.markInvalid(payload);
      } else if (mode === 'mark_suspect') {
        result = await curationAPI.markSuspect(payload);
      } else if (mode === 'restore_quality') {
        result = await curationAPI.restoreQuality(payload);
      } else {
        await curationAPI.addDeviationNote({
          measurement_ids: ids,
          reason: reason.trim() || undefined,
          note: note.trim(),
        });
      }
      await finishMutation(
        'Curation action applied.',
        result ? mutationRevision(result, runId) : undefined
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Curation action failed');
    } finally {
      setSubmitting(false);
    }
  }

  async function submitEditValue() {
    const trimmedValue = editValue.trim();
    const numericValue = Number(trimmedValue);
    if (
      !editMeasurementId.trim() ||
      !editReason.trim() ||
      !trimmedValue ||
      !Number.isFinite(numericValue)
    ) {
      setError('Measurement ID, numeric value, and reason are required.');
      return;
    }

    try {
      setSubmitting(true);
      setError(null);
      const result = await curationAPI.editValue(editMeasurementId.trim(), {
        reason: editReason.trim(),
        value_numeric: numericValue,
      });
      setEditOpen(false);
      setEditMeasurementId('');
      setEditReason('');
      setEditValue('');
      await finishMutation('Value edit applied.', mutationRevision(result, runId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Value edit failed');
    } finally {
      setSubmitting(false);
    }
  }

  async function reverseAction(actionId: string, reason: string): Promise<boolean> {
    try {
      setSubmitting(true);
      setError(null);
      const result = await curationAPI.reverseAction(actionId, { reason });
      await finishMutation('Curation action reversed.', mutationRevision(result, runId));
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reverse failed');
      return false;
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Data Quality Actions</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 lg:grid-cols-[180px_minmax(220px,1fr)_minmax(220px,1fr)_auto]">
            <div className="space-y-2">
              <Label htmlFor="curation-action">Action</Label>
              <Select value={mode} onValueChange={(value) => setMode(value as CurationMode)}>
                <SelectTrigger id="curation-action" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="mark_suspect">Mark suspect</SelectItem>
                  <SelectItem value="mark_invalid">Mark invalid</SelectItem>
                  <SelectItem value="restore_quality">Restore quality</SelectItem>
                  <SelectItem value="add_deviation_note">Deviation note</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="curation-measurement-ids">Measurement IDs</Label>
              <Input
                id="curation-measurement-ids"
                value={measurementIds}
                onChange={(event) => setMeasurementIds(event.target.value)}
                placeholder="UUIDs separated by commas"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="curation-primary-text">
                {mode === 'add_deviation_note' ? 'Note' : 'Reason'}
              </Label>
              <Input
                id="curation-primary-text"
                value={mode === 'add_deviation_note' ? note : reason}
                onChange={(event) =>
                  mode === 'add_deviation_note'
                    ? setNote(event.target.value)
                    : setReason(event.target.value)
                }
              />
            </div>
            <div className="flex items-end gap-2">
              <Button onClick={submitSelectionAction} disabled={submitting}>
                <IconDeviceFloppy className="mr-2 size-4" />
                Apply
              </Button>
              <Dialog open={editOpen} onOpenChange={setEditOpen}>
                <DialogTrigger asChild>
                  <Button variant="outline" disabled={submitting}>
                    <IconShieldExclamation className="mr-2 size-4" />
                    Edit value
                  </Button>
                </DialogTrigger>
                <DialogContent>
                  <DialogHeader>
                    <DialogTitle>Confirm Value Edit</DialogTitle>
                    <DialogDescription className="sr-only">
                      Correct one curated measurement value.
                    </DialogDescription>
                  </DialogHeader>
                  <div className="grid gap-3">
                    <Label htmlFor="curation-edit-measurement-id">Measurement ID</Label>
                    <Input
                      id="curation-edit-measurement-id"
                      value={editMeasurementId}
                      onChange={(event) => setEditMeasurementId(event.target.value)}
                    />
                    <Label htmlFor="curation-edit-value">Numeric value</Label>
                    <Input
                      id="curation-edit-value"
                      value={editValue}
                      type="number"
                      onChange={(event) => setEditValue(event.target.value)}
                    />
                    <Label htmlFor="curation-edit-reason">Reason</Label>
                    <Input
                      id="curation-edit-reason"
                      value={editReason}
                      onChange={(event) => setEditReason(event.target.value)}
                    />
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setEditOpen(false)}>
                      Cancel
                    </Button>
                    <Button onClick={submitEditValue} disabled={submitting}>
                      Confirm edit
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            </div>
          </div>
          {mode === 'add_deviation_note' && (
            <div className="space-y-2">
              <Label htmlFor="curation-deviation-reason">Reason</Label>
              <Input
                id="curation-deviation-reason"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </div>
          )}
          {error && <p className="text-sm text-destructive">{error}</p>}
          {message && <p className="text-sm text-muted-foreground">{message}</p>}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Curation History</CardTitle>
        </CardHeader>
        <CardContent>
          {loading ? (
            <Skeleton className="h-40 w-full" />
          ) : actions.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              No curation actions recorded for this run.
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Action</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Actor</TableHead>
                  <TableHead>Affected</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead className="text-right">Reverse</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {actions.map((action) => (
                  <TableRow key={action.id}>
                    <TableCell className="font-medium">{actionLabel(action.action_type)}</TableCell>
                    <TableCell>
                      <StatusBadge status={action.status} />
                    </TableCell>
                    <TableCell>{action.actor}</TableCell>
                    <TableCell>{action.affected_count}</TableCell>
                    <TableCell>{formatTimestamp(action.created_at)}</TableCell>
                    <TableCell className="text-right">
                      {action.status === 'applied' && (
                        <ReverseActionDialog
                          action={action}
                          disabled={submitting}
                          onReverse={reverseAction}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
