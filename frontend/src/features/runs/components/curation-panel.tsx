'use client';

import { IconDeviceFloppy, IconRotate, IconShieldExclamation } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { toast } from 'sonner';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { StatusMetaBadge } from '@/components/ui/badge';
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
import type {
  CurationAction,
  CurationJobReceipt,
  CurationMetric,
  CurationMutationResponse,
  StoredPoint,
} from '@/lib/api/endpoints/curation';
import { curationAPI } from '@/lib/api/endpoints/curation';
import { countLabel } from '@/lib/count-label';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode, NEUTRAL, processStatusMeta, QUALITY_META } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { PointAddress } from '@/lib/validation/curation.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useCurationCommand } from '../hooks/use-curation-command';
import { type CurationJobOutcome, useReversalJob } from '../hooks/use-curation-job';
import { runKeys } from '../lib/query-keys';
import { CURATION_DENIED } from '../lib/run-write';
import { permitsWorkspaceWrite } from '../lib/workspace-role';

const HISTORY_PAGE_SIZE = 50;
const NO_ACTIONS: CurationAction[] = [];
const NO_METRICS: CurationMetric[] = [];
const NO_POINTS: StoredPoint[] = [];

const CURATION_STATUSES = {
  applied: true,
  reversed: true,
  failed: true,
} satisfies Record<CurationAction['status'], true>;

function pointAddress(point: StoredPoint): PointAddress {
  return {
    data_source_id: point.data_source_id,
    column_name: point.column_name,
    row_index: point.row_index,
  };
}

function pointKey(point: StoredPoint): string {
  return JSON.stringify([point.data_source_id, point.column_name, point.row_index]);
}

type CurationMode = 'mark_invalid' | 'mark_suspect' | 'restore_quality' | 'add_deviation_note';

interface CurationPanelProps {
  runId: string;
  onRunDataChanged: (dataRevision?: DataRevision) => void;
}

/**
 * A queued reversal answers with a job receipt. Only a receipt carries both its id and the
 * job it queued, so a field either shape might gain later cannot route one as the other.
 */
function isCurationJobReceipt(
  response: CurationMutationResponse | CurationJobReceipt
): response is CurationJobReceipt {
  return 'receipt_id' in response && 'result' in response;
}

function mutationRevision(
  response: CurationMutationResponse,
  runId: string
): DataRevision | undefined {
  return response.run_data_revisions?.find((entry) => entry.run_id === runId)?.data_revision;
}

function parseHours(value: string): number | null {
  return value.trim() === '' ? null : Number(value);
}

function pointLabel(point: StoredPoint): string {
  return `${formatElapsedHours(point.time_hours)} · ${formatMeasurement(
    point.curated_value_numeric,
    point.unit
  )} · ${Object.hasOwn(QUALITY_META, point.curated_quality) ? point.curated_quality : 'unknown quality'}`;
}

interface ReverseActionDialogProps {
  action: CurationAction;
  disabled: boolean;
  blockedReason: string | undefined;
  onReverse: (actionId: string, reason: string) => Promise<boolean>;
}

function ReverseActionDialog({
  action,
  disabled,
  blockedReason,
  onReverse,
}: ReverseActionDialogProps) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);

  function submitReverse() {
    const trimmedReason = reason.trim();
    if (trimmedReason.length < 3) {
      setReasonError('Reason must be at least 3 characters.');
      return;
    }
    setReasonError(null);
    onReverse(action.id, trimmedReason)
      .then((reversed) => {
        if (!reversed) return;
        setOpen(false);
        setReason('');
      })
      .catch((failure: unknown) => setReasonError(getApiErrorMessage(failure)));
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <span title={blockedReason}>
        <DialogTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            disabled={disabled || blockedReason !== undefined}
            aria-label={`Reverse ${humanizeCode(action.action_type)}`}
          >
            <IconRotate className="size-4" />
          </Button>
        </DialogTrigger>
      </span>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Reverse curation action</DialogTitle>
          <DialogDescription className="sr-only">
            Reverse a recorded curation action.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 text-sm">
          <div className="grid gap-1">
            <span className="text-muted-foreground">Action type</span>
            <span>{humanizeCode(action.action_type)}</span>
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
  const { principal, scopeKey } = useCurrentUser();
  const canCurate = permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist');
  const writeBlockedReason = canCurate ? undefined : CURATION_DENIED;
  const command = useCurationCommand();
  const submitting = command.busy;
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [mode, setMode] = useState<CurationMode>('mark_suspect');
  const [metricId, setMetricId] = useState('');
  const [startHours, setStartHours] = useState('');
  const [endHours, setEndHours] = useState('');
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  const [editPointKey, setEditPointKey] = useState('');
  const [editReason, setEditReason] = useState('');
  const [editValue, setEditValue] = useState('');
  const [editOpen, setEditOpen] = useState(false);

  const [historyOffset, setHistoryOffset] = useState(0);

  // staleTime 0 keeps the read-on-open the tab always had: assay entry and other screens
  // change these rows without invalidating these keys.
  const history = useQuery({
    queryKey: runKeys.curationActions(scopeKey, runId, historyOffset),
    queryFn: () =>
      curationAPI.listRunActions(runId, { limit: HISTORY_PAGE_SIZE, offset: historyOffset }),
    staleTime: 0,
  });
  const metricList = useQuery({
    queryKey: runKeys.curationMetrics(scopeKey, runId),
    queryFn: () => curationAPI.listRunCurationMetrics(runId),
    enabled: canCurate,
    staleTime: 0,
  });
  const rowWindow = {
    measurementTypeId: metricId,
    startHours: parseHours(startHours),
    endHours: parseHours(endHours),
  };
  const rows = useQuery({
    queryKey: runKeys.curationRows(scopeKey, runId, rowWindow),
    queryFn: async () => (await curationAPI.listMetricMeasurements(runId, rowWindow)).measurements,
    enabled: canCurate && metricId !== '',
    staleTime: 0,
  });
  const { refetch: refetchHistory } = history;
  const { refetch: refetchMetrics } = metricList;
  const { refetch: refetchRows } = rows;
  const actions = history.data?.actions ?? NO_ACTIONS;
  const metrics = metricList.data?.metrics ?? NO_METRICS;
  const selected = rows.data ?? NO_POINTS;
  const readError = history.error ?? metricList.error ?? rows.error;
  const shownError = error ?? command.error;

  const finishMutation = useCallback(
    async (
      successMessage: string,
      dataRevision?: DataRevision,
      refreshRun = dataRevision !== undefined
    ) => {
      setMessage(successMessage);
      setReason('');
      setNote('');
      try {
        await Promise.all([
          refetchHistory({ throwOnError: true }),
          refetchMetrics({ throwOnError: true }),
          ...(metricId ? [refetchRows({ throwOnError: true })] : []),
        ]);
        if (refreshRun) onRunDataChanged(dataRevision);
      } catch (refetchError) {
        logError(refetchError);
        setError('Data may be stale; please refresh.');
      }
    },
    [refetchHistory, refetchMetrics, refetchRows, metricId, onRunDataChanged]
  );
  const reverseJob = useReversalJob(runId, settleReverseJob);

  function handleActionFailure(failure: unknown) {
    toast.error(getApiErrorMessage(failure));
  }

  async function submitSelectionAction() {
    const points = selected.map(pointAddress);
    if (points.length === 0 || (mode !== 'add_deviation_note' && !reason.trim())) {
      setError('Select measurements and enter a reason.');
      return;
    }
    if (mode === 'add_deviation_note' && !note.trim()) {
      setError('Note is required.');
      return;
    }

    setError(null);
    const selectionQuery = {
      measurement_type_id: metricId,
      start_hours: parseHours(startHours),
      end_hours: parseHours(endHours),
    };
    const payload = {
      points,
      reason: reason.trim(),
      selection_query: selectionQuery,
    };
    if (mode === 'add_deviation_note') {
      const noted = await command.addDeviationNote({
        points,
        reason: reason.trim() || undefined,
        note: note.trim(),
        selection_query: selectionQuery,
      });
      if (noted) await finishMutation('Curation action applied.');
      return;
    }
    const write = {
      mark_invalid: command.markInvalid,
      mark_suspect: command.markSuspect,
      restore_quality: command.restoreQuality,
    }[mode];
    const result = await write(payload);
    if (result) await finishMutation('Curation action applied.', mutationRevision(result, runId));
  }

  async function submitEditValue() {
    const trimmedValue = editValue.trim();
    const numericValue = Number(trimmedValue);
    const editPoint = selected.find((point) => pointKey(point) === editPointKey);
    if (!editPoint || !editReason.trim() || !trimmedValue || !Number.isFinite(numericValue)) {
      setError('Measurement, numeric value, and reason are required.');
      return;
    }

    setError(null);
    const result = await command.editValue({
      point: pointAddress(editPoint),
      measurement_type_id: editPoint.measurement_type_id,
      unit: editPoint.unit ?? null,
      reason: editReason.trim(),
      value_numeric: numericValue,
    });
    if (!result) {
      // The typed number was in the unit the refused read showed; it must not carry over.
      setEditValue('');
      await Promise.all([refetchMetrics(), refetchRows()]);
      return;
    }
    setEditOpen(false);
    setEditPointKey('');
    setEditReason('');
    setEditValue('');
    await finishMutation('Value edit applied.', mutationRevision(result, runId));
  }

  async function reverseAction(actionId: string, reason: string): Promise<boolean> {
    setError(null);
    const result = await command.reverseAction(actionId, { reason });
    if (!result) return false;
    if (isCurationJobReceipt(result)) {
      setMessage(null);
      reverseJob.track(result.result.id);
    } else {
      await finishMutation('Curation action reversed.', mutationRevision(result, runId));
    }
    return true;
  }

  function settleReverseJob(outcome: CurationJobOutcome) {
    if ('error' in outcome) {
      setError(getApiErrorMessage(outcome.error));
    } else if (outcome.job.status === 'completed') {
      void finishMutation('Curation action reversed.', outcome.job.result?.data_revision);
    } else if (outcome.job.status === 'superseded') {
      void finishMutation(
        'Replaced by a newer reprocess.',
        outcome.job.result?.data_revision,
        true
      );
    } else {
      setError(outcome.job.safe_error_message ?? 'The reversal could not be completed.');
      void refetchHistory();
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Data quality actions</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* Radix Select opens on pointerdown regardless of a disabled fieldset, so the Selects
              also take `disabled` themselves. */}
          <fieldset disabled={!canCurate} className="min-w-0 space-y-4">
            <div className="grid gap-3 lg:grid-cols-[160px_minmax(180px,1fr)_96px_96px_minmax(200px,1fr)_auto]">
              <div className="space-y-2">
                <Label htmlFor="curation-action">Action</Label>
                <Select
                  value={mode}
                  onValueChange={(value) => setMode(value as CurationMode)}
                  disabled={!canCurate}
                >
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
                <Label htmlFor="curation-metric">Metric</Label>
                <Select value={metricId} onValueChange={setMetricId} disabled={!canCurate}>
                  <SelectTrigger id="curation-metric" className="w-full">
                    <SelectValue placeholder="Select metric" />
                  </SelectTrigger>
                  <SelectContent>
                    {metrics.map((metric) => (
                      <SelectItem key={metric.id} value={metric.id}>
                        {metric.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="curation-start-hours">From (h)</Label>
                <Input
                  id="curation-start-hours"
                  type="number"
                  value={startHours}
                  onChange={(event) => setStartHours(event.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="curation-end-hours">To (h)</Label>
                <Input
                  id="curation-end-hours"
                  type="number"
                  value={endHours}
                  onChange={(event) => setEndHours(event.target.value)}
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
                {/* title goes on the wrapper span: `disabled:pointer-events-none` suppresses
                    hover on the button, so a title on the button itself never fires. */}
                <span title={writeBlockedReason}>
                  <Button
                    onClick={() => {
                      submitSelectionAction().catch(handleActionFailure);
                    }}
                    disabled={submitting || rows.isFetching}
                  >
                    <IconDeviceFloppy className="mr-2 size-4" />
                    Apply
                  </Button>
                </span>
                <Dialog open={editOpen} onOpenChange={setEditOpen}>
                  <span title={writeBlockedReason}>
                    <DialogTrigger asChild>
                      <Button
                        variant="outline"
                        disabled={submitting || rows.isFetching || selected.length === 0}
                      >
                        <IconShieldExclamation className="mr-2 size-4" />
                        Edit value
                      </Button>
                    </DialogTrigger>
                  </span>
                  <DialogContent>
                    <DialogHeader>
                      <DialogTitle>Confirm value edit</DialogTitle>
                      <DialogDescription className="sr-only">
                        Correct the value of one measurement.
                      </DialogDescription>
                    </DialogHeader>
                    <div className="grid gap-3">
                      <Label htmlFor="curation-edit-measurement">Measurement</Label>
                      <Select value={editPointKey} onValueChange={setEditPointKey}>
                        <SelectTrigger id="curation-edit-measurement" className="w-full">
                          <SelectValue placeholder="Select measurement" />
                        </SelectTrigger>
                        <SelectContent>
                          {selected.map((point) => (
                            <SelectItem key={pointKey(point)} value={pointKey(point)}>
                              {pointLabel(point)}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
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
                      <Button
                        onClick={() => {
                          submitEditValue().catch(handleActionFailure);
                        }}
                        disabled={submitting}
                      >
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
          </fieldset>
          {writeBlockedReason && (
            <p className="text-sm text-muted-foreground">{writeBlockedReason}</p>
          )}
          {metricId ? (
            <p className="text-sm text-muted-foreground">
              {countLabel(selected.length, 'measurement')} selected
            </p>
          ) : null}
          {shownError && <p className="text-sm text-destructive">{shownError}</p>}
          {readError && (
            <LoadError
              error={readError}
              onRetry={() => {
                if (history.error) void refetchHistory();
                if (metricList.error) void refetchMetrics();
                if (rows.error) void refetchRows();
              }}
            />
          )}
          {message && <p className="text-sm text-muted-foreground">{message}</p>}
          {reverseJob.active && (
            <p role="status" className="text-sm text-muted-foreground">
              Reversal in progress.
            </p>
          )}
          {reverseJob.unreadable && (
            <div role="alert" className="space-y-2 text-sm">
              <p>Reversal status could not be read.</p>
              <Button
                variant="outline"
                size="sm"
                disabled={reverseJob.rechecking}
                onClick={reverseJob.recheck}
              >
                {reverseJob.rechecking ? 'Checking status…' : 'Retry status'}
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Curation history</CardTitle>
        </CardHeader>
        <CardContent>
          {history.isPending ? (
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
                    <TableCell className="font-medium">
                      {humanizeCode(action.action_type)}
                    </TableCell>
                    <TableCell className="space-x-1">
                      <StatusMetaBadge
                        meta={
                          Object.hasOwn(CURATION_STATUSES, action.status)
                            ? processStatusMeta(action.status)
                            : { ...NEUTRAL, label: 'Unknown status' }
                        }
                      />
                      {action.replay_outcomes.some(
                        ({ outcome }) => outcome !== 'replayed' && outcome !== 'orphaned'
                      ) && <StatusMetaBadge meta={processStatusMeta('unknown_replay_outcome')} />}
                      {action.status === 'applied' &&
                        action.replay_outcomes.some(({ outcome }) => outcome === 'orphaned') && (
                          <StatusMetaBadge meta={processStatusMeta('orphaned')} />
                        )}
                    </TableCell>
                    <TableCell>{action.actor}</TableCell>
                    <TableCell>{action.affected_count}</TableCell>
                    <TableCell>{formatTimestamp(action.created_at)}</TableCell>
                    <TableCell className="text-right">
                      {action.status === 'applied' && (
                        <ReverseActionDialog
                          action={action}
                          disabled={submitting || reverseJob.busy}
                          blockedReason={writeBlockedReason}
                          onReverse={reverseAction}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {history.data && (
            <TablePagination
              offset={historyOffset}
              limit={HISTORY_PAGE_SIZE}
              total={history.data.total}
              onOffsetChange={setHistoryOffset}
              label="Curation history pages"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
