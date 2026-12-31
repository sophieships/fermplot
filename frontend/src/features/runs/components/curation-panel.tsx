import { IconDeviceFloppy } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { StatusUnavailable } from '@/components/status-unavailable';
import { TablePagination } from '@/components/table-pagination';
import { StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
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
import {
  type ChangeReason,
  type RequiredChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { countLabel } from '@/lib/count-label';
import { parseElapsedHours } from '@/lib/elapsed-hours-input';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode, NEUTRAL, processStatusMeta } from '@/lib/status';
import { toast } from '@/lib/toast';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { PointAddress } from '@/lib/validation/curation.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { useCurationCommand } from '../hooks/use-curation-command';
import { type CurationJobOutcome, useReversalJob } from '../hooks/use-curation-job';
import { CURATION_DENIED } from '../lib/run-write';
import { EditValueDialog, ReverseActionDialog } from './curation-dialogs';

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

type CurationMode = 'mark_invalid' | 'mark_suspect' | 'restore_quality' | 'add_deviation_note';

interface CurationPanelProps {
  runId: string;
  onRunDataChanged: (dataRevision?: DataRevision) => void;
}

// Check both keys so a single field added to CurationMutationResponse cannot match as a job receipt.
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
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);
  const [editOpen, setEditOpen] = useState(false);

  const [historyOffset, setHistoryOffset] = useState(0);

  // staleTime: 0 forces a refetch on mount because other screens mutate these rows without
  // invalidating these query keys.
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
  const start = parseElapsedHours(startHours);
  const end = parseElapsedHours(endHours);
  const validHours = start !== undefined && end !== undefined;
  const rowWindow = {
    measurementTypeId: metricId,
    startHours: start ?? null,
    endHours: end ?? null,
  };
  const rows = useQuery({
    queryKey: runKeys.curationRows(scopeKey, runId, rowWindow),
    queryFn: async () => (await curationAPI.listMetricMeasurements(runId, rowWindow)).measurements,
    enabled: canCurate && metricId !== '' && validHours,
    staleTime: 0,
  });
  const { refetch: refetchHistory } = history;
  const { refetch: refetchMetrics } = metricList;
  const { refetch: refetchRows } = rows;
  const actions = history.data?.actions ?? NO_ACTIONS;
  const metrics = metricList.data?.metrics ?? NO_METRICS;
  const selected = validHours ? (rows.data ?? NO_POINTS) : NO_POINTS;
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
      setChangeReason(null);
      setChangeReasonNote('');
      setChangeReasonError(null);
      try {
        await Promise.all([
          refetchHistory({ throwOnError: true }),
          refetchMetrics({ throwOnError: true }),
          ...(metricId && validHours ? [refetchRows({ throwOnError: true })] : []),
        ]);
        if (refreshRun) onRunDataChanged(dataRevision);
      } catch (refetchError) {
        logError(refetchError);
        setError('Data may be stale; please refresh.');
      }
    },
    [refetchHistory, refetchMetrics, refetchRows, metricId, validHours, onRunDataChanged]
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
    const reasonValue = { change_reason: changeReason, change_reason_note: changeReasonNote };
    const reasonValidation = validateChangeReason(reasonValue, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(reasonValue);
    if (reasonValidation || !reasonPayload) {
      setChangeReasonError(reasonValidation);
      return;
    }

    setError(null);
    setChangeReasonError(null);
    const selectionQuery = {
      measurement_type_id: metricId,
      start_hours: rowWindow.startHours,
      end_hours: rowWindow.endHours,
    };
    const payload = {
      points,
      reason: reason.trim(),
      selection_query: selectionQuery,
      ...reasonPayload,
    };
    if (mode === 'add_deviation_note') {
      const noted = await command.addDeviationNote({
        points,
        reason: reason.trim() || undefined,
        note: note.trim(),
        selection_query: selectionQuery,
        ...reasonPayload,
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

  async function submitEditValue(payload: {
    point: StoredPoint;
    valueNumeric: number;
    reason: string;
    changeReason: RequiredChangeReason;
  }): Promise<boolean> {
    setError(null);
    const result = await command.editValue({
      point: pointAddress(payload.point),
      measurement_type_id: payload.point.measurement_type_id,
      unit: payload.point.unit ?? null,
      reason: payload.reason,
      value_numeric: payload.valueNumeric,
      ...payload.changeReason,
    });
    if (!result) {
      await Promise.all([refetchMetrics(), refetchRows()]);
      return false;
    }
    await finishMutation('Value edit applied.', mutationRevision(result, runId));
    return true;
  }

  async function reverseAction(
    actionId: string,
    reverseReason: string,
    reverseChangeReason: RequiredChangeReason
  ): Promise<boolean> {
    setError(null);
    const result = await command.reverseAction(actionId, {
      reason: reverseReason,
      ...reverseChangeReason,
    });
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
          <fieldset disabled={!canCurate} className="@container min-w-0 space-y-4">
            <div className="grid gap-3 @lg:grid-cols-2 @3xl:grid-cols-3 @5xl:grid-cols-[160px_minmax(180px,1fr)_96px_96px_minmax(200px,1fr)_auto]">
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
                  inputMode="decimal"
                  aria-invalid={start === undefined}
                  value={startHours}
                  onChange={(event) => setStartHours(event.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="curation-end-hours">To (h)</Label>
                <Input
                  id="curation-end-hours"
                  inputMode="decimal"
                  aria-invalid={end === undefined}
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
              <div className="flex flex-wrap items-end gap-2">
                {/* title goes on the wrapper span: `disabled:pointer-events-none` suppresses
                    hover on the button, so a title on the button itself never fires. */}
                <span title={writeBlockedReason}>
                  <Button
                    onClick={() => {
                      submitSelectionAction().catch(handleActionFailure);
                    }}
                    disabled={submitting || rows.isFetching || !validHours}
                  >
                    <IconDeviceFloppy className="mr-2 size-4" />
                    Apply
                  </Button>
                </span>
                <EditValueDialog
                  open={editOpen}
                  onOpenChange={setEditOpen}
                  selected={selected}
                  disabled={submitting}
                  triggerDisabled={submitting || rows.isFetching || selected.length === 0}
                  blockedReason={writeBlockedReason}
                  onSubmit={submitEditValue}
                  onError={setError}
                  onFailure={handleActionFailure}
                />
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
            <ChangeReasonField
              idPrefix="curation-change-reason"
              required
              disabled={!canCurate || submitting}
              reason={changeReason}
              note={changeReasonNote}
              error={changeReasonError}
              onReasonChange={(next) => {
                setChangeReason(next);
                if (changeReasonError) setChangeReasonError(null);
              }}
              onNoteChange={(next) => {
                setChangeReasonNote(next);
                if (changeReasonError) setChangeReasonError(null);
              }}
            />
          </fieldset>
          {writeBlockedReason && (
            <p className="text-sm text-muted-foreground">{writeBlockedReason}</p>
          )}
          {!validHours ? (
            <p role="alert" className="text-sm text-destructive">
              Enter hours as a number, such as 1.5 or 1,5.
            </p>
          ) : metricId ? (
            <p className="text-sm text-muted-foreground">
              {countLabel(selected.length, 'measurement')} selected
            </p>
          ) : null}
          {shownError && (
            <p role="alert" className="text-sm text-destructive">
              {shownError}
            </p>
          )}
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
          {message && (
            <p role="status" className="text-sm text-muted-foreground">
              {message}
            </p>
          )}
          {reverseJob.active && (
            <p role="status" className="text-sm text-muted-foreground">
              Reversal in progress.
            </p>
          )}
          {reverseJob.unreadable && (
            <StatusUnavailable
              error={reverseJob.error}
              retry={reverseJob.recheck}
              fetching={reverseJob.rechecking}
            />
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
