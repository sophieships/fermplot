import { IconRotate, IconShieldExclamation } from '@tabler/icons-react';
import { useState } from 'react';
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
import { humanizeCode, QUALITY_META } from '@/lib/status';
import { pointAddressKey } from '@/lib/validation/curation.schema';

function pointLabel(point: StoredPoint): string {
  return `${formatElapsedHours(point.time_hours)} · ${formatMeasurement(
    point.curated_value_numeric,
    point.unit
  )} · ${Object.hasOwn(QUALITY_META, point.curated_quality) ? point.curated_quality : 'unknown quality'}`;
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
  const [editPointKey, setEditPointKey] = useState('');
  const [editReason, setEditReason] = useState('');
  const [editValue, setEditValue] = useState('');
  const [changeReason, setChangeReason] = useState<ChangeReason | null>(null);
  const [changeReasonNote, setChangeReasonNote] = useState('');
  const [changeReasonError, setChangeReasonError] = useState<string | null>(null);

  async function submitEditValue() {
    const trimmedValue = editValue.trim();
    const numericValue = Number(trimmedValue);
    const editPoint = selected.find((point) => pointAddressKey(point) === editPointKey);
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
    onOpenChange(false);
    setEditPointKey('');
    setEditReason('');
    setEditValue('');
    setChangeReason(null);
    setChangeReasonNote('');
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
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
          <Select value={editPointKey} onValueChange={setEditPointKey}>
            <SelectTrigger id="curation-edit-measurement" className="w-full">
              <SelectValue placeholder="Select measurement" />
            </SelectTrigger>
            <SelectContent>
              {selected.map((point) => (
                <SelectItem key={pointAddressKey(point)} value={pointAddressKey(point)}>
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
          <Button variant="outline" onClick={() => onOpenChange(false)}>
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
