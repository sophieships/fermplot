import { IconCircleCheck, IconRefresh } from '@tabler/icons-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
import { TablePagination } from '@/components/table-pagination';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { UnitPicker } from '@/components/unit-picker';
import { useIngestionCommand } from '@/hooks/use-ingestion-command';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import {
  type ChangeReason,
  type RequiredChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { useMappingCommand } from '../hooks/use-mapping-command';
import { MAPPING_REVIEW_DENIED } from '../lib/metric-mapping-write';

interface MappingReviewPanelProps {
  runId: string;
}

const MAPPINGS_PAGE_SIZE = 100;

const RESOLUTION_METHODS = {
  exact: true,
  fuzzy: true,
  manual: true,
  unresolved: true,
  profile: true,
} satisfies Record<MetricMapping['resolution_method'], true>;

function hasKnownResolutionMethod(mapping: MetricMapping): boolean {
  return Object.hasOwn(RESOLUTION_METHODS, mapping.resolution_method);
}

function reprocessOutcome(
  status: IngestionAcceptedResponse['status']
): { message: string } | { failure: string } {
  switch (status) {
    case 'pending':
    case 'running':
      return { message: 'Reprocessing the source.' };
    case 'completed':
      return { message: 'Source reprocessed.' };
    case 'superseded':
      return { message: 'A newer reprocess replaced this one.' };
    case 'failed':
      return { failure: 'Reprocessing failed.' };
    case 'dead_letter':
      return { failure: 'Reprocessing stopped after a failure and will not restart by itself.' };
  }
}

function UnitCell({
  mapping,
  children,
}: {
  mapping: MetricMapping;
  children?: React.ReactNode;
}): React.ReactElement {
  const labels: Record<string, string> = {
    resolved: 'Resolved',
    absent: 'No unit assigned',
    absent_default: 'Metric default',
    explicit_unresolved: 'Unknown unit',
  };
  const label = Object.hasOwn(labels, mapping.unit_resolution)
    ? labels[mapping.unit_resolution]
    : 'Unknown unit resolution';
  const unresolved = mapping.unit_resolution === 'explicit_unresolved';
  const unit = formatUnitSymbol(mapping.unit?.symbol);

  return (
    <div className="min-w-36 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        {unit && <span>{unit}</span>}
        <Badge variant={unresolved ? 'outline' : 'secondary'}>{label}</Badge>
      </div>
      <div className="max-w-56 break-words text-xs text-muted-foreground">
        {mapping.unit_symbol_raw === null ? 'No unit in file' : `File: ${mapping.unit_symbol_raw}`}
      </div>
      {unresolved && (
        <div className="max-w-56 text-xs text-muted-foreground">
          Resolve the unit before reprocessing this source.
        </div>
      )}
      {children}
    </div>
  );
}

function UnitConfirm({
  mapping,
  disabled,
  onConfirm,
}: {
  mapping: MetricMapping;
  disabled: boolean;
  onConfirm: (unitId: string) => void;
}): React.ReactElement {
  const [unitId, setUnitId] = useState('');
  // Confirming the unit a profile rule already gives would pin the mapping with no decision.
  const keepsProfileUnit = mapping.resolution_method === 'profile' && unitId === mapping.unit?.id;

  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      <UnitPicker
        metricCode={mapping.current_metric?.code ?? null}
        admissibleUnitIds={mapping.admissible_unit_ids}
        value={unitId}
        onValueChange={setUnitId}
        disabled={disabled}
        ariaLabel={`Unit for ${mapping.original_column}`}
      />
      {unitId && !keepsProfileUnit && (
        <Button size="sm" disabled={disabled} onClick={() => onConfirm(unitId)}>
          Confirm and reprocess
        </Button>
      )}
    </div>
  );
}

function MetricCell({
  mapping,
  disabled,
  onAnswer,
  onAssign,
}: {
  mapping: MetricMapping;
  disabled: boolean;
  onAnswer: (code: string | null) => void;
  onAssign: (code: string) => void;
}): React.ReactElement {
  return (
    <div className="space-y-1">
      {mapping.current_metric && (
        <div className="text-xs text-muted-foreground">{mapping.current_metric.code}</div>
      )}
      {!mapping.current_metric && !mapping.is_confirmed && mapping.candidates.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {mapping.candidates.map((candidate) => (
            <Button
              key={candidate.code}
              variant="outline"
              size="sm"
              disabled={disabled}
              onClick={() => onAnswer(candidate.code)}
            >
              {candidate.display_name ?? humanizeCode(candidate.code)}
            </Button>
          ))}
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => onAnswer(null)}>
            None of these
          </Button>
        </div>
      )}
      <MetricPicker
        className="min-w-[12rem]"
        ariaLabel={`Metric for ${mapping.original_column}`}
        label={mapping.current_metric?.display_name}
        placeholder="Assign metric…"
        disabled={disabled}
        selectedIds={mapping.current_metric ? [mapping.current_metric.id] : []}
        onSelect={(metric) => onAssign(metric.code)}
      />
    </div>
  );
}

function MappingState({
  mapping,
  disabled,
  onConfirm,
}: {
  mapping: MetricMapping;
  disabled: boolean;
  onConfirm: () => void;
}): React.ReactElement | null {
  if (!hasKnownResolutionMethod(mapping)) return <Badge variant="secondary">Unknown</Badge>;
  // The rule was approved with its revision. Confirming would keep this binding after a later
  // revision changes the rule.
  if (mapping.resolution_method === 'profile' && !mapping.is_confirmed) {
    const profile = mapping.source_profile;
    return profile ? (
      <span className="text-sm text-muted-foreground">
        {`From ${profile.name}, revision ${profile.revision.revision_number}`}
      </span>
    ) : null;
  }
  if (mapping.current_metric === null) {
    return <Badge variant="outline">{mapping.is_confirmed ? 'Left out' : 'Needs mapping'}</Badge>;
  }
  if (mapping.is_confirmed) {
    return (
      <Badge variant="secondary">
        <IconCircleCheck className="size-3" />
        Confirmed
      </Badge>
    );
  }
  return (
    <Button size="sm" onClick={onConfirm} disabled={disabled}>
      Confirm
    </Button>
  );
}

export function MappingReviewPanel({ runId }: MappingReviewPanelProps) {
  const [mappings, setMappings] = useState<MetricMapping[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  /** Why each confirmed mapping still needs its source reprocessed, by mapping ID. */
  const [owedReprocess, setOwedReprocess] = useState<ReadonlyMap<string, string>>(new Map());
  const [reprocessTarget, setReprocessTarget] = useState<{
    mapping: MetricMapping;
    unitId?: string;
  } | null>(null);
  const [reprocessReason, setReprocessReason] = useState<ChangeReason | null>(null);
  const [applyLayout, setApplyLayout] = useState(false);
  const [reprocessNote, setReprocessNote] = useState('');
  const [reprocessReasonError, setReprocessReasonError] = useState<string | null>(null);
  const command = useMappingCommand();
  const ingestion = useIngestionCommand();
  const { principal } = useCurrentUser();
  const canReview = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');

  const latestLoad = useRef(0);

  const load = useCallback(() => {
    const generation = ++latestLoad.current;
    setLoading(true);
    setLoadError(null);
    metricMappingsAPI
      .listForRun(runId, { limit: MAPPINGS_PAGE_SIZE, offset })
      .then((response) => {
        if (generation !== latestLoad.current) return;
        setMappings(response.mappings);
        setTotal(response.total);
      })
      .catch((err: unknown) => {
        if (generation === latestLoad.current) setLoadError(err);
      })
      .finally(() => {
        if (generation === latestLoad.current) setLoading(false);
      });
  }, [runId, offset]);

  useEffect(() => {
    load();
  }, [load]);

  // The row is replaced from the response, not refetched: a reload would blank every other
  // row's picker while it ran.
  async function applyToRow(
    mapping: MetricMapping,
    write: () => Promise<MetricMapping | null>,
    done: string
  ) {
    setPendingId(mapping.id);
    setLoadError(null);
    setMessage(null);
    const updated = await write();
    setPendingId(null);
    if (updated === null) return;
    replaceRow(updated);
    setMessage(done);
  }

  function replaceRow(updated: MetricMapping) {
    setMappings((current) => current.map((row) => (row.id === updated.id ? updated : row)));
  }

  function openReprocessDialog(mapping: MetricMapping, unitId?: string) {
    setApplyLayout(false);
    setReprocessTarget({ mapping, unitId });
    setReprocessReason(null);
    setReprocessNote('');
    setReprocessReasonError(null);
  }

  async function submitReprocessDialog() {
    if (!reprocessTarget) return;
    const value = { change_reason: reprocessReason, change_reason_note: reprocessNote };
    const validation = validateChangeReason(value, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(value);
    if (validation || !reasonPayload) {
      setReprocessReasonError(validation);
      return;
    }
    const target = reprocessTarget;
    setReprocessReasonError(null);
    setReprocessTarget(null);
    if (target.unitId) {
      await confirmAndReprocess(target.mapping, target.unitId, reasonPayload);
    } else {
      await reprocess(target.mapping, reasonPayload);
    }
  }

  async function confirmAndReprocess(
    mapping: MetricMapping,
    unitId: string,
    changeReason: RequiredChangeReason
  ) {
    setPendingId(mapping.id);
    setLoadError(null);
    setMessage(null);
    const updated = await command.confirmWithUnit(mapping.id, unitId);
    if (updated === null) {
      setPendingId(null);
      return;
    }
    replaceRow(updated);
    await reprocess(updated, changeReason);
  }

  async function reprocess(mapping: MetricMapping, changeReason: RequiredChangeReason) {
    setPendingId(mapping.id);
    setMessage(null);
    const owe = (failure: string) =>
      setOwedReprocess((current) => new Map(current).set(mapping.id, failure));
    const body = applyLayout
      ? { ...changeReason, apply_mapping_to_layout: mapping.id }
      : changeReason;
    const job = await ingestion.reprocess(mapping, body, owe);
    setPendingId(null);
    if (job === null) return;
    const outcome = reprocessOutcome(job.status);
    if ('failure' in outcome) {
      owe(outcome.failure);
      return;
    }
    setOwedReprocess((current) => {
      const next = new Map(current);
      next.delete(mapping.id);
      return next;
    });
    setMessage(`${mapping.original_column} confirmed. ${outcome.message}`);
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle>Metric mappings</CardTitle>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <IconRefresh className="mr-2 size-4" />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {!canReview && !loading && mappings.length > 0 && (
          <p className="text-sm text-muted-foreground">{MAPPING_REVIEW_DENIED}</p>
        )}
        {loadError != null && <LoadError error={loadError} onRetry={load} />}
        {command.error && (
          <p role="alert" className="text-sm text-destructive">
            {command.error}
          </p>
        )}
        {message && (
          <p role="status" className="text-sm text-muted-foreground">
            {message}
          </p>
        )}
        {loading ? (
          <Skeleton className="h-56 w-full" />
        ) : mappings.length === 0 && offset === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            No metric mappings recorded for this run.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Column</TableHead>
                <TableHead>Metric</TableHead>
                <TableHead>Unit</TableHead>
                <TableHead>Method</TableHead>
                <TableHead>Confidence</TableHead>
                <TableHead>Rows</TableHead>
                <TableHead className="text-right">State</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {mappings.map((mapping) => (
                <TableRow key={mapping.id}>
                  <TableCell className="font-medium">{mapping.original_column}</TableCell>
                  <TableCell>
                    <MetricCell
                      mapping={mapping}
                      disabled={!canReview || pendingId !== null}
                      onAnswer={(code) =>
                        void applyToRow(
                          mapping,
                          () => command.answer(mapping.id, code),
                          code === null
                            ? `${mapping.original_column} left out.`
                            : `${mapping.original_column} confirmed. Reprocess the source to update existing data and plots.`
                        )
                      }
                      onAssign={(code) =>
                        void applyToRow(
                          mapping,
                          () => command.assignMetric(mapping.id, code),
                          `${mapping.original_column} mapped to ${code}. Confirm it, then reprocess the source to update existing data and plots.`
                        )
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <UnitCell mapping={mapping}>
                      {canReview && owedReprocess.has(mapping.id) ? (
                        <div className="space-y-1 pt-1">
                          {pendingId !== mapping.id && (
                            <p role="alert" className="max-w-56 text-xs text-destructive">
                              {owedReprocess.get(mapping.id)}
                            </p>
                          )}
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={pendingId !== null}
                            onClick={() => openReprocessDialog(mapping)}
                          >
                            Retry reprocess
                          </Button>
                        </div>
                      ) : (
                        canReview &&
                        hasKnownResolutionMethod(mapping) && (
                          <UnitConfirm
                            key={mapping.current_metric?.id ?? ''}
                            mapping={mapping}
                            disabled={pendingId !== null}
                            onConfirm={(unitId) => openReprocessDialog(mapping, unitId)}
                          />
                        )
                      )}
                    </UnitCell>
                  </TableCell>
                  <TableCell>
                    {hasKnownResolutionMethod(mapping)
                      ? humanizeCode(mapping.resolution_method)
                      : 'Unknown resolution method'}
                  </TableCell>
                  <TableCell>{Math.round(mapping.confidence)}%</TableCell>
                  <TableCell>{mapping.source_data_context.raw_count ?? '—'}</TableCell>
                  <TableCell className="text-right">
                    <MappingState
                      mapping={mapping}
                      disabled={!canReview || pendingId !== null}
                      // The confirm route, not PATCH's `confirm` flag: it records a REVIEW in the audit log.
                      onConfirm={() =>
                        void applyToRow(
                          mapping,
                          () => command.confirm(mapping.id),
                          `${mapping.original_column} confirmed. Reprocess the source to update existing data and plots.`
                        )
                      }
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <TablePagination
          offset={offset}
          limit={MAPPINGS_PAGE_SIZE}
          total={total}
          onOffsetChange={setOffset}
          label="Mapping pages"
        />
      </CardContent>
      <Dialog
        open={reprocessTarget !== null}
        onOpenChange={(open) => {
          if (!open && pendingId === null) setReprocessTarget(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reprocess source</DialogTitle>
            <DialogDescription className="sr-only">
              Select a change reason before reprocessing this data source.
            </DialogDescription>
          </DialogHeader>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={applyLayout}
              onChange={(event) => setApplyLayout(event.target.checked)}
            />
            Apply to unassigned columns with this name in all current and future files of this
            layout
          </label>
          <ChangeReasonField
            idPrefix="mapping-reprocess-reason"
            required
            disabled={pendingId !== null}
            reason={reprocessReason}
            note={reprocessNote}
            error={reprocessReasonError}
            onReasonChange={(next) => {
              setReprocessReason(next);
              if (reprocessReasonError) setReprocessReasonError(null);
            }}
            onNoteChange={(next) => {
              setReprocessNote(next);
              if (reprocessReasonError) setReprocessReasonError(null);
            }}
          />
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setReprocessTarget(null)}
              disabled={pendingId !== null}
            >
              Cancel
            </Button>
            <Button onClick={() => void submitReprocessDialog()} disabled={pendingId !== null}>
              Reprocess
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
