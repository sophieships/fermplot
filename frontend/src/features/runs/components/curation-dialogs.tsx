import { IconRotate, IconShieldExclamation } from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { Button } from '@/components/ui/button';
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
import type { CurationAction, StoredPoint } from '@/lib/api/endpoints/curation';
import {
  type ChangeReason,
  type RequiredChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatElapsedHours, formatMeasurement } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { observationOriginLabel } from '@/lib/series-identity';
import { humanizeCode, QUALITY_META } from '@/lib/status';
import { pointAddressKey } from '@/lib/validation/curation.schema';

/** Elapsed time to the tenth of an hour, or as finely as it takes (to 0.0001 h) to part near times. */
function distinctTimeLabels(points: readonly StoredPoint[]): string[] {
  const timesByTenth = new Map<string, Set<number>>();
  for (const { time_hours } of points) {
    const tenth = formatElapsedHours(time_hours);
    timesByTenth.set(tenth, (timesByTenth.get(tenth) ?? new Set()).add(time_hours));
  }
  const decimalsByTenth = new Map(
    [...timesByTenth].map(([tenth, times]) => [
      tenth,
      [1, 2, 3].find(
        (decimals) =>
          new Set([...times].map((time) => formatElapsedHours(time, decimals))).size === times.size
      ) ?? 4,
    ])
  );
  return points.map(({ time_hours }) =>
    formatElapsedHours(time_hours, decimalsByTenth.get(formatElapsedHours(time_hours)))
  );
}

function repeated(labels: readonly string[]): Set<string> {
  const seen = new Set<string>();
  const repeats = new Set<string>();
  for (const label of labels) (seen.has(label) ? repeats : seen).add(label);
  return repeats;
}

function labelPoints(points: readonly StoredPoint[]): { point: StoredPoint; label: string }[] {
  const times = distinctTimeLabels(points);
  const sharedTimes = repeated(times);
  const labels = points.map((point, index) => {
    const parts = [
      times[index],
      formatMeasurement(point.curated_value_numeric, point.unit),
      Object.hasOwn(QUALITY_META, point.curated_quality)
        ? point.curated_quality
        : 'unknown quality',
    ];
    if (sharedTimes.has(times[index]))
      parts.push(observationOriginLabel({ kind: 'source_cell', ...point }));
    return parts.join(' · ');
  });
  const sharedLabels = repeated(labels);
  return points.map((point, index) => ({
    point,
    label: sharedLabels.has(labels[index])
      ? `${labels[index]} · source ${point.data_source_id.slice(0, 8)}`
      : labels[index],
  }));
}

export interface ReverseActionDialogProps {
  action: CurationAction;
  disabled: boolean;
  blockedReason: string | undefined;
  onReverse: (
    actionId: string,
    reason: string,
    changeReason: RequiredChangeReason
  ) => Promise<boolean>;
}

export function ReverseActionDialog({
  action,
  disabled,
  blockedReason,
  onReverse,
}: ReverseActionDialogProps) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);

  function submitReverse() {
    const trimmedReason = reason.trim();
    if (trimmedReason.length < 3) {
      setReasonError('Reason must be at least 3 characters.');
      return;
    }
    const reasonValue = { change_reason: changeReason, change_reason_note: changeReasonNote };
    const validation = validateChangeReason(reasonValue, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(reasonValue);
    if (validation || !reasonPayload) {
      setChangeReasonError(validation);
      return;
    }
    setReasonError(null);
    setChangeReasonError(null);
    onReverse(action.id, trimmedReason, reasonPayload)
      .then((reversed) => {
        if (!reversed) return;
        setOpen(false);
        setReason('');
        setChangeReason(null);
        setChangeReasonNote('');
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
          <ChangeReasonField
            idPrefix={`reverse-change-reason-${action.id}`}
            required
            disabled={disabled}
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

function findPoint(points: readonly StoredPoint[], key: string): StoredPoint | null {
  return points.find((point) => pointAddressKey(point) === key) ?? null;
}

export interface EditValueDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  selected: readonly StoredPoint[];
  disabled: boolean;
  triggerDisabled: boolean;
  blockedReason: string | undefined;
  onSubmit: (payload: {
    point: StoredPoint;
    valueNumeric: number;
    reason: string;
    changeReason: RequiredChangeReason;
  }) => Promise<boolean>;
  onError: (message: string) => void;
  onFailure: (failure: unknown) => void;
}

export function EditValueDialog({
  open,
  onOpenChange,
  selected,
  disabled,
  triggerDisabled,
  blockedReason,
  onSubmit,
  onError,
  onFailure,
}: EditValueDialogProps) {
  const [picked, setPicked] = useState<StoredPoint | null>(null);
  const [editReason, setEditReason] = useState('');
  const [editValue, setEditValue] = useState('');
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);
  const options = useMemo(() => labelPoints(selected), [selected]);
  const editPoint = picked && findPoint(selected, pointAddressKey(picked));

  function resetDraft() {
    setPicked(null);
    setEditReason('');
    setEditValue('');
    setChangeReason(null);
    setChangeReasonNote('');
    setChangeReasonError(null);
  }

  // Points of one metric can carry different units, so a value typed for one must not reach another.
  function pickPoint(key: string) {
    if (picked) resetDraft();
    setPicked(findPoint(selected, key));
  }

  function changeOpen(next: boolean) {
    if (!next) resetDraft();
    onOpenChange(next);
  }

  // A refetch can remap the picked measurement while the dialog is open, and the typed value
  // would then be submitted in the new unit.
  if (
    picked &&
    (editPoint?.measurement_type_id !== picked.measurement_type_id ||
      editPoint.unit !== picked.unit)
  )
    resetDraft();

  async function submitEditValue() {
    const trimmedValue = editValue.trim();
    const numericValue = Number(trimmedValue);
    if (!editPoint || !editReason.trim() || !trimmedValue || !Number.isFinite(numericValue)) {
      onError('Measurement, numeric value, and reason are required.');
      return;
    }
    const reasonValue = { change_reason: changeReason, change_reason_note: changeReasonNote };
    const validation = validateChangeReason(reasonValue, { required: true });
    const reasonPayload = toRequiredChangeReasonPayload(reasonValue);
    if (validation || !reasonPayload) {
      setChangeReasonError(validation);
      return;
    }
    setChangeReasonError(null);
    const applied = await onSubmit({
      point: editPoint,
      valueNumeric: numericValue,
      reason: editReason.trim(),
      changeReason: reasonPayload,
    });
    if (!applied) {
      // Clear editValue on refusal: the typed value matches the prior unit and must not carry over.
      setEditValue('');
      return;
    }
    changeOpen(false);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <span title={blockedReason}>
        <DialogTrigger asChild>
          <Button variant="outline" disabled={triggerDisabled}>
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
          <Select value={picked ? pointAddressKey(picked) : ''} onValueChange={pickPoint}>
            <SelectTrigger id="curation-edit-measurement" className="w-full">
              <SelectValue placeholder="Select measurement" />
            </SelectTrigger>
            <SelectContent>
              {options.map(({ point, label }) => (
                <SelectItem key={pointAddressKey(point)} value={pointAddressKey(point)}>
                  {label}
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
          <ChangeReasonField
            idPrefix="curation-edit-change-reason"
            required
            disabled={disabled}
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
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => changeOpen(false)}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              submitEditValue().catch(onFailure);
            }}
            disabled={disabled}
          >
            Confirm edit
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
