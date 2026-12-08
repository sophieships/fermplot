'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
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
import {
  type AssayResultRead,
  assayResultsAPI,
  type CorrectionRead,
  type SampleRead,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';
import { textareaClass } from '@/lib/textarea-class';
import { type DataRevision, DatetimeSchema } from '@/lib/validation/common.schema';
import { WithdrawalKindSchema } from '@/lib/validation/samples.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useSampleCommand } from '../hooks/use-sample-command';
import { runKeys } from '../lib/query-keys';
import { WITHDRAWAL_KIND_LABELS } from '../lib/withdrawal-kind';

type Target = { result: AssayResultRead; sampleCode: string } | { samples: SampleRead[] };

interface Props {
  runId: string;
  dataRevision?: DataRevision;
  target: Target;
  canCorrect: boolean;
  triggerLabel?: string;
  onCorrected: (revision: DataRevision) => void;
}

const JsonValue = z.union([z.record(z.string(), z.unknown()), z.array(z.unknown())]);
const SAMPLE_FIELDS = [
  ['sample_time_hours', 'Collection time (h)'],
  ['sample_ts_utc', 'Collection timestamp'],
  ['volume_ml', 'Withdrawal volume (mL)'],
  ['withdrawal_kind', 'Withdrawal kind'],
] as const;

function reportedValue(snapshot: Record<string, unknown>) {
  const value = snapshot.value_numeric ?? snapshot.value_text ?? snapshot.value_json;
  const sign = snapshot.censoring === 'left' ? '<' : snapshot.censoring === 'right' ? '>' : '';
  return sign + showValue(value);
}

function showValue(value: unknown): string {
  if (value == null) return '—';
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

function CorrectionHistory({ edits, assay }: { edits: CorrectionRead[]; assay: boolean }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Correction history</h3>
      <ul className="space-y-3 text-sm">
        {edits.toReversed().map((edit) => (
          <li key={edit.data_revision} className="border-t pt-2 break-words">
            <p className="text-muted-foreground">
              {edit.actor} · {formatTimestamp(edit.corrected_at)} · Revision {edit.data_revision}
            </p>
            <p>{edit.reason}</p>
            {assay ? (
              <p>
                {reportedValue(edit.before)} → {reportedValue(edit.after)}
              </p>
            ) : (
              <dl>
                {SAMPLE_FIELDS.filter(([field]) => field in edit.after).map(([field, label]) => (
                  <div key={field}>
                    <dt className="inline">{label} </dt>
                    <dd className="inline">
                      {showValue(edit.before[field])} → {showValue(edit.after[field])}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function AssayCorrectionDialog({
  runId,
  dataRevision,
  target,
  canCorrect,
  triggerLabel,
  onCorrected,
}: Props) {
  const [open, setOpen] = useState(false);
  const [sampleId, setSampleId] = useState('');
  const [revision, setRevision] = useState<DataRevision>();
  const { scopeKey } = useCurrentUser();
  const command = useSampleCommand(runId, {
    permissionDenied: 'Only scientists and admins can correct observations.',
  });
  const result = 'result' in target ? target.result : undefined;
  const samples = 'samples' in target ? target.samples : [];
  const sample = samples.find((item) => item.id === sampleId);
  const id = result?.id ?? sample?.id;
  const history = useQuery({
    queryKey: runKeys.correctionHistory(scopeKey, runId, result ? 'assay_result' : 'sample', id),
    enabled: open && id !== undefined,
    queryFn: () =>
      result ? assayResultsAPI.corrections(result.id) : samplesAPI.corrections(sampleId),
  });
  const edits = history.data?.corrections;
  const [formError, setFormError] = useState<string | null>(null);
  const subject = result ? 'result' : 'sample';
  const action = canCorrect ? `Correct ${subject}` : `${result ? 'Result' : 'Sample'} history`;

  async function submit(data: FormData) {
    setFormError(null);
    const reason = String(data.get('reason') ?? '').trim();
    if (!reason) {
      setFormError('Enter a reason.');
      return;
    }
    if (id === undefined) return;
    const value = String(data.get('value') ?? '');
    let receipt;
    if (result?.value_json != null) {
      let json: unknown;
      try {
        json = JSON.parse(value);
      } catch (error) {
        setFormError(getApiErrorMessage(error));
        return;
      }
      const parsed = JsonValue.safeParse(json);
      if (!parsed.success) {
        setFormError('Enter a JSON object or array.');
        return;
      }
      receipt = await command.correctAssay(id, { reason, value_json: parsed.data });
    } else if (result) {
      receipt = await command.correctAssay(
        id,
        result.value_text != null
          ? { reason, value_text: value }
          : { reason, value_numeric: Number(value) }
      );
    } else {
      const hours = data.get('hours');
      const timestamp = String(data.get('timestamp') ?? '').trim();
      const volume = data.get('volume');
      const kind = WithdrawalKindSchema.safeParse(data.get('withdrawal_kind')).data;
      if (!hours && !timestamp && !volume && !kind) {
        setFormError('Enter a corrected time, withdrawal volume, or withdrawal kind.');
        return;
      }
      if (timestamp && !DatetimeSchema.safeParse(timestamp).success) {
        setFormError('Enter an ISO 8601 timestamp with a UTC offset, such as Z or -08:00.');
        return;
      }
      receipt = await command.correctSample(
        id,
        {
          reason,
          ...(hours && { sample_time_hours: Number(hours) }),
          ...(timestamp && { sample_ts_utc: timestamp }),
          ...(volume && { volume_ml: Number(volume) }),
          ...(kind && { withdrawal_kind: kind }),
        },
        revision
      );
    }
    if (receipt) {
      onCorrected(receipt.result.data_revision);
      setOpen(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (command.busy) return;
        setOpen(next);
        if (next) {
          setFormError(null);
          setRevision(dataRevision);
        }
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          {triggerLabel ?? action}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{action}</DialogTitle>
          <DialogDescription className="sr-only">
            Recorded observation and correction history.
          </DialogDescription>
        </DialogHeader>
        {result ? (
          <p className="text-sm">
            {result.metric_display_name} · {'sampleCode' in target && target.sampleCode}
          </p>
        ) : (
          <Select value={sampleId} onValueChange={setSampleId} disabled={command.busy}>
            <SelectTrigger aria-label="Sample">
              <SelectValue placeholder="Select sample" />
            </SelectTrigger>
            <SelectContent>
              {samples.map((item) => (
                <SelectItem key={item.id} value={item.id}>
                  {item.sample_code}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        {canCorrect && id !== undefined && (
          <form
            key={id}
            onSubmit={(event) => {
              event.preventDefault();
              void submit(new FormData(event.currentTarget));
            }}
          >
            <fieldset className="space-y-3" disabled={command.busy}>
              {result ? (
                <Label className="grid">
                  {result.censoring ? 'Reported bound' : 'Reported value'}
                  {result.unit_symbol ? ` (${result.unit_symbol})` : ''}
                  {result.value_json != null ? (
                    <textarea
                      className={textareaClass}
                      name="value"
                      required
                      defaultValue={JSON.stringify(result.value_json)}
                    />
                  ) : (
                    <Input
                      name="value"
                      required
                      type={result.value_text == null ? 'number' : 'text'}
                      step="any"
                      defaultValue={result.value_text ?? result.value_numeric ?? ''}
                    />
                  )}
                </Label>
              ) : (
                <>
                  <Label className="grid">
                    Collection time (h)
                    <Input
                      name="hours"
                      type="number"
                      step="any"
                      placeholder={String(sample?.sample_time_hours ?? '')}
                    />
                  </Label>
                  <Label className="grid">
                    Collection timestamp (ISO 8601 with offset)
                    <Input name="timestamp" placeholder={sample?.sample_ts_utc ?? undefined} />
                  </Label>
                  <Label className="grid">
                    Withdrawal volume (mL)
                    <Input
                      name="volume"
                      type="number"
                      step="any"
                      placeholder={String(sample?.volume_ml ?? '')}
                    />
                  </Label>
                  {revision !== undefined && (
                    <Label className="grid">
                      Withdrawal kind
                      <select
                        name="withdrawal_kind"
                        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                        defaultValue=""
                      >
                        <option value="">
                          {sample && WITHDRAWAL_KIND_LABELS[sample.withdrawal_kind]}
                        </option>
                        {Object.entries(WITHDRAWAL_KIND_LABELS).map(([kind, label]) => (
                          <option key={kind} value={kind}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </Label>
                  )}
                </>
              )}
              <Label className="grid">
                Reason
                <textarea className={textareaClass} name="reason" required maxLength={2000} />
              </Label>
              {(formError ?? command.error) && (
                <p role="alert" className="text-error">
                  {formError ?? command.error}
                </p>
              )}
              <Button type="submit">Save correction</Button>
            </fieldset>
          </form>
        )}
        {history.isError && (
          <LoadError error={history.error} onRetry={() => void history.refetch()} />
        )}
        {id !== undefined && history.isPending && <p role="status">Loading history…</p>}
        {edits?.length ? <CorrectionHistory edits={edits} assay={!!result} /> : null}
        {!canCorrect && edits?.length === 0 && <p>No corrections recorded.</p>}
      </DialogContent>
    </Dialog>
  );
}
