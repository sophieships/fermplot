"use client";

import {
  IconDeviceFloppy,
  IconRotate,
  IconShieldExclamation,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { curationAPI } from "@/lib/api/endpoints/curation";
import { getApiErrorMessage, logError } from "@/lib/error-utils";
import type { DataRevision } from "@/lib/validation/common.schema";
import type {
  CurationAction,
  CurationMutationResponse,
  NormalizedMeasurement,
} from "@/lib/validation/curation.schema";
import { countLabel } from "@/lib/count-label";
import {
  formatElapsedHours,
  formatMeasurement,
} from "@/lib/format-measurement";
import { formatTimestamp } from "@/lib/format-timestamp";
import { useCurrentUser } from "@/providers/auth-provider";
import { CURATION_DENIED, runWriteErrorMessage } from "../lib/run-write";
import { permitsWorkspaceWrite } from "../lib/workspace-role";

const NO_ACTIONS: CurationAction[] = [];
const NO_MEASUREMENTS: NormalizedMeasurement[] = [];

type CurationMode =
  "mark_invalid" | "mark_suspect" | "restore_quality" | "add_deviation_note";

interface CurationPanelProps {
  runId: string;
  onRunDataChanged: (dataRevision?: DataRevision) => void;
}

function mutationRevision(
  response: CurationMutationResponse,
  runId: string,
): DataRevision | undefined {
  return response.run_data_revisions?.find((entry) => entry.run_id === runId)
    ?.data_revision;
}

interface MetricOption {
  id: string;
  label: string;
}

function metricOptions(measurements: NormalizedMeasurement[]): MetricOption[] {
  const labels = new Map<string, string>();
  for (const measurement of measurements) {
    if (!labels.has(measurement.measurement_type_id))
      labels.set(
        measurement.measurement_type_id,
        measurement.variable_display_name,
      );
  }
  return [...labels]
    .map(([id, label]) => ({ id, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

function parseHours(value: string): number | null {
  return value.trim() === "" ? null : Number(value);
}

function measurementLabel(measurement: NormalizedMeasurement): string {
  return `${formatElapsedHours(measurement.time_hours)} · ${formatMeasurement(
    measurement.value_numeric,
    measurement.unit,
  )}`;
}

function actionLabel(actionType: string): string {
  return actionType.replaceAll("_", " ");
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
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);

  async function submitReverse() {
    const trimmedReason = reason.trim();
    if (trimmedReason.length < 3) {
      setReasonError("Reason must be at least 3 characters.");
      return;
    }
    setReasonError(null);
    const reversed = await onReverse(action.id, trimmedReason);
    if (reversed) {
      setOpen(false);
      setReason("");
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <span title={blockedReason}>
        <DialogTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            disabled={disabled || blockedReason !== undefined}
            aria-label={`Reverse ${actionLabel(action.action_type)}`}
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
            <span>{actionLabel(action.action_type)}</span>
          </div>
          <div className="grid gap-1">
            <span className="text-muted-foreground">Created</span>
            <span>{formatTimestamp(action.created_at)}</span>
          </div>
          <div className="grid gap-1">
            <span className="text-muted-foreground">Original reason</span>
            <span>{action.reason || "--"}</span>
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
            {reasonError && (
              <p className="text-sm text-destructive">{reasonError}</p>
            )}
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
  // Every curation route requires `require_workspace_scientist` (`backend/app/api/endpoints/curation.py`).
  const canCurate = permitsWorkspaceWrite(
    principal?.active_workspace?.role,
    "scientist",
  );
  const writeBlockedReason = canCurate ? undefined : CURATION_DENIED;
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [mode, setMode] = useState<CurationMode>("mark_suspect");
  const [metricId, setMetricId] = useState("");
  const [startHours, setStartHours] = useState("");
  const [endHours, setEndHours] = useState("");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [editMeasurementId, setEditMeasurementId] = useState("");
  const [editReason, setEditReason] = useState("");
  const [editValue, setEditValue] = useState("");
  const [editOpen, setEditOpen] = useState(false);

  // staleTime 0 keeps the read-on-open the tab always had: assay entry and other screens
  // change these rows without invalidating this key.
  const curation = useQuery({
    queryKey: ["curation", scopeKey, runId],
    queryFn: async () => {
      const [actionList, measurementList] = await Promise.all([
        curationAPI.listRunActions(runId),
        curationAPI.listRunMeasurements(runId),
      ]);
      return {
        actions: actionList.actions,
        measurements: measurementList.measurements,
      };
    },
    staleTime: 0,
  });
  const { refetch: refetchCuration } = curation;
  const actions = curation.data?.actions ?? NO_ACTIONS;
  const measurements = curation.data?.measurements ?? NO_MEASUREMENTS;
  const shownError =
    error ?? (curation.error ? getApiErrorMessage(curation.error) : null);

  const metrics = useMemo(() => metricOptions(measurements), [measurements]);
  const selected = useMemo(() => {
    const start = parseHours(startHours);
    const end = parseHours(endHours);
    return measurements.filter(
      (measurement) =>
        measurement.measurement_type_id === metricId &&
        (start === null || measurement.time_hours >= start) &&
        (end === null || measurement.time_hours <= end),
    );
  }, [measurements, metricId, startHours, endHours]);

  const finishMutation = useCallback(
    async (successMessage: string, dataRevision?: DataRevision) => {
      setMessage(successMessage);
      setReason("");
      setNote("");
      try {
        await refetchCuration({ throwOnError: true });
        if (dataRevision) onRunDataChanged(dataRevision);
      } catch (refetchError) {
        logError(refetchError);
        setError("Data may be stale; please refresh.");
      }
    },
    [refetchCuration, onRunDataChanged],
  );

  async function submitSelectionAction() {
    const ids = selected.map((measurement) => measurement.id);
    if (ids.length === 0 || (mode !== "add_deviation_note" && !reason.trim())) {
      setError("Select measurements and enter a reason.");
      return;
    }
    if (mode === "add_deviation_note" && !note.trim()) {
      setError("Note is required.");
      return;
    }

    try {
      setSubmitting(true);
      setError(null);
      const selectionQuery = {
        measurement_type_id: metricId,
        start_hours: parseHours(startHours),
        end_hours: parseHours(endHours),
      };
      const payload = {
        measurement_ids: ids,
        reason: reason.trim(),
        selection_query: selectionQuery,
      };
      let result: CurationMutationResponse | null = null;
      if (mode === "mark_invalid") {
        result = await curationAPI.markInvalid(payload);
      } else if (mode === "mark_suspect") {
        result = await curationAPI.markSuspect(payload);
      } else if (mode === "restore_quality") {
        result = await curationAPI.restoreQuality(payload);
      } else {
        await curationAPI.addDeviationNote({
          measurement_ids: ids,
          reason: reason.trim() || undefined,
          note: note.trim(),
          selection_query: selectionQuery,
        });
      }
      await finishMutation(
        "Curation action applied.",
        result ? mutationRevision(result, runId) : undefined,
      );
    } catch (err) {
      setError(runWriteErrorMessage(err, CURATION_DENIED));
    } finally {
      setSubmitting(false);
    }
  }

  async function submitEditValue() {
    const trimmedValue = editValue.trim();
    const numericValue = Number(trimmedValue);
    if (
      !selected.some((measurement) => measurement.id === editMeasurementId) ||
      !editReason.trim() ||
      !trimmedValue ||
      !Number.isFinite(numericValue)
    ) {
      setError("Measurement, numeric value, and reason are required.");
      return;
    }

    try {
      setSubmitting(true);
      setError(null);
      const result = await curationAPI.editValue(editMeasurementId, {
        reason: editReason.trim(),
        value_numeric: numericValue,
      });
      setEditOpen(false);
      setEditMeasurementId("");
      setEditReason("");
      setEditValue("");
      await finishMutation(
        "Value edit applied.",
        mutationRevision(result, runId),
      );
    } catch (err) {
      setError(runWriteErrorMessage(err, CURATION_DENIED));
    } finally {
      setSubmitting(false);
    }
  }

  async function reverseAction(
    actionId: string,
    reason: string,
  ): Promise<boolean> {
    try {
      setSubmitting(true);
      setError(null);
      const result = await curationAPI.reverseAction(actionId, { reason });
      await finishMutation(
        "Curation action reversed.",
        mutationRevision(result, runId),
      );
      return true;
    } catch (err) {
      setError(runWriteErrorMessage(err, CURATION_DENIED));
      return false;
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Data quality actions</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* A disabled fieldset disables every control inside it, the Select triggers included. */}
          <fieldset disabled={!canCurate} className="min-w-0 space-y-4">
            <div className="grid gap-3 lg:grid-cols-[160px_minmax(180px,1fr)_96px_96px_minmax(200px,1fr)_auto]">
              <div className="space-y-2">
                <Label htmlFor="curation-action">Action</Label>
                <Select
                  value={mode}
                  onValueChange={(value) => setMode(value as CurationMode)}
                >
                  <SelectTrigger id="curation-action" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="mark_suspect">Mark suspect</SelectItem>
                    <SelectItem value="mark_invalid">Mark invalid</SelectItem>
                    <SelectItem value="restore_quality">
                      Restore quality
                    </SelectItem>
                    <SelectItem value="add_deviation_note">
                      Deviation note
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="curation-metric">Metric</Label>
                <Select value={metricId} onValueChange={setMetricId}>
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
                  {mode === "add_deviation_note" ? "Note" : "Reason"}
                </Label>
                <Input
                  id="curation-primary-text"
                  value={mode === "add_deviation_note" ? note : reason}
                  onChange={(event) =>
                    mode === "add_deviation_note"
                      ? setNote(event.target.value)
                      : setReason(event.target.value)
                  }
                />
              </div>
              <div className="flex items-end gap-2">
                {/* title goes on the wrapper span: `disabled:pointer-events-none` suppresses hover on
                  the button, so a title on the button itself never fires. */}
                <span title={writeBlockedReason}>
                  <Button onClick={submitSelectionAction} disabled={submitting}>
                    <IconDeviceFloppy className="mr-2 size-4" />
                    Apply
                  </Button>
                </span>
                <Dialog open={editOpen} onOpenChange={setEditOpen}>
                  <span title={writeBlockedReason}>
                    <DialogTrigger asChild>
                      <Button
                        variant="outline"
                        disabled={submitting || selected.length === 0}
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
                        Correct one curated measurement value.
                      </DialogDescription>
                    </DialogHeader>
                    <div className="grid gap-3">
                      <Label htmlFor="curation-edit-measurement">
                        Measurement
                      </Label>
                      <Select
                        value={editMeasurementId}
                        onValueChange={setEditMeasurementId}
                      >
                        <SelectTrigger
                          id="curation-edit-measurement"
                          className="w-full"
                        >
                          <SelectValue placeholder="Select measurement" />
                        </SelectTrigger>
                        <SelectContent>
                          {selected.map((measurement) => (
                            <SelectItem
                              key={measurement.id}
                              value={measurement.id}
                            >
                              {measurementLabel(measurement)}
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
                      <Button
                        variant="outline"
                        onClick={() => setEditOpen(false)}
                      >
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
            {mode === "add_deviation_note" && (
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
            <p className="text-sm text-muted-foreground">
              {writeBlockedReason}
            </p>
          )}
          {metricId ? (
            <p className="text-sm text-muted-foreground">
              {countLabel(selected.length, "measurement")} selected
            </p>
          ) : null}
          {shownError && (
            <p className="text-sm text-destructive">{shownError}</p>
          )}
          {message && (
            <p className="text-sm text-muted-foreground">{message}</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Curation history</CardTitle>
        </CardHeader>
        <CardContent>
          {curation.isPending ? (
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
                      {actionLabel(action.action_type)}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={action.status} />
                    </TableCell>
                    <TableCell>{action.actor}</TableCell>
                    <TableCell>{action.affected_count}</TableCell>
                    <TableCell>{formatTimestamp(action.created_at)}</TableCell>
                    <TableCell className="text-right">
                      {action.status === "applied" && (
                        <ReverseActionDialog
                          action={action}
                          disabled={submitting}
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
        </CardContent>
      </Card>
    </div>
  );
}
