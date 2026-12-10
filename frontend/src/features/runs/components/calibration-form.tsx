import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useRef, useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { DialogFooter } from '@/components/ui/dialog';
import { type CommandHold, commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { useUnitCatalogue } from '@/hooks/use-unit-symbols';
import {
  type CalibrationDeclaration,
  runCalibrationsAPI,
} from '@/lib/api/endpoints/run-calibrations';
import { type RunDetail, type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { CALIBRATIONS_DENIED, commandRefusal } from '../lib/run-write';
import {
  bindFields,
  listAllMetrics,
  MetricSelect,
  NumberField,
  readFieldRefusal,
  statedNumber,
  TextField,
} from './declaration-fields';
import { DryWeightFactorHint } from './dry-weight-factor-hint';

const PAGE_SIZE = 200;
const FACTOR = statedNumber('Enter a factor.').pipe(z.number().positive());
const empty = { metric_id: '', g_per_l_per_unit: '', note: '' };
const refusal = commandRefusal(CALIBRATIONS_DENIED);
type Revision = RunDetail['data_revision'];
type Outcome = Pick<RunDetail, 'id' | 'name'> & { status: string };
type HeldCommand = NonNullable<ReturnType<CommandHold['read']>> & { revision: Revision };
type Attempt = { id: string; signature: string; revision: Revision; error?: string };

async function listStudyRuns(experimentId: string, signal: AbortSignal) {
  const runs: RunListItem[] = [];
  for (;;) {
    const page = await runsAPI.list(
      {
        experiment_id: experimentId,
        limit: PAGE_SIZE,
        offset: runs.length,
        sort: 'name',
        order: 'asc',
      },
      { signal }
    );
    runs.push(...page.runs);
    if (!page.runs.length || runs.length >= page.total) return runs;
  }
}

function dryWeightAtTen(factor: number) {
  const product = factor * 10;
  if (Number.isFinite(product)) return formatMeasurementValue(product);
  const [mantissa, exponent] = factor.toExponential(3).split('e');
  return `${mantissa}e${Number(exponent) + 1}`;
}

export function CalibrationForm({
  run,
  busy,
  onBusyChange,
  onClose,
}: {
  run: RunDetail;
  busy: boolean;
  onBusyChange: (busy: boolean) => void;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [draft, setDraft] = useState(empty);
  const [selected, setSelected] = useState<string[]>([]);
  const [outcomes, setOutcomes] = useState<Outcome[]>([]);
  const [fieldError, setFieldError] = useState<ReturnType<typeof readFieldRefusal>>(null);
  const held = useRef(new Map<string, HeldCommand>());
  const active = useRef<Attempt | null>(null);
  const { experiment_id: experimentId } = run;
  const studyKey = runKeys.calibrationStudyRuns(scopeKey, experimentId);
  const study = useQuery({
    queryKey: studyKey,
    queryFn: experimentId ? ({ signal }) => listStudyRuns(experimentId, signal) : skipToken,
  });
  const metrics = useQuery({
    queryKey: runKeys.volumeMetrics(scopeKey),
    queryFn: ({ signal }) => listAllMetrics(signal),
    staleTime: 5 * 60 * 1000,
  });
  const units = useUnitCatalogue();
  const command = useReceiptCommand({
    invalidate: [],
    hold: {
      read: () => active.current && (held.current.get(active.current.signature) ?? null),
      write: (entry) => {
        if (active.current)
          held.current.set(entry.signature, { ...entry, revision: active.current.revision });
      },
      clear: () => {
        if (active.current) held.current.delete(active.current.signature);
      },
    },
    refusal: (failure) => {
      const detail = readFieldRefusal(failure, 'calibration_invalid');
      if (detail && active.current?.id === run.id) setFieldError(detail);
      const result = detail ? { error: detail.message } : refusal(failure);
      if (active.current && result) active.current.error = result.error;
      return result;
    },
  });
  const opticalDensity = (metrics.data ?? []).filter(
    ({ quantity_kind }) => quantity_kind === 'optical_density'
  );
  const metric = opticalDensity.find(({ id }) => id === draft.metric_id);
  const unit = units.symbols.get(metric?.default_unit_id ?? '');
  const factor = FACTOR.safeParse(draft.g_per_l_per_unit);
  const noteTooLong = Array.from(draft.note).length > 500;
  const noteValid = !!draft.note.trim() && !noteTooLong;
  const others = (study.data ?? []).filter(({ id }) => id !== run.id);
  const field = bindFields(
    'calibration',
    draft,
    (next) => {
      setDraft(next);
      setFieldError(null);
    },
    (key) => (fieldError?.field === key ? fieldError.message : undefined)
  );

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current || !metric || !factor.success || !noteValid) return;
    onBusyChange(true);
    setFieldError(null);
    setOutcomes([]);
    const body: CalibrationDeclaration = { g_per_l_per_unit: factor.data, note: draft.note };
    const targets = [run, ...others.filter(({ id }) => selected.includes(id))];
    try {
      for (const { id, name, data_revision } of targets) {
        const signature = commandSignature('run.calibration.declare', [id, metric.id, body]);
        const attempt: Attempt = {
          id,
          signature,
          revision: held.current.get(signature)?.revision ?? data_revision,
        };
        active.current = attempt;
        const receipt = await command.run(signature, (key) =>
          runCalibrationsAPI.declare(id, metric.id, body, key)
        );
        const status = receipt
          ? receipt.result.data_revision === attempt.revision
            ? 'Unchanged'
            : 'Declared'
          : attempt.error
            ? `Refused. ${attempt.error}`
            : 'Unconfirmed. Submit again to retry.';
        setOutcomes((previous) => [...previous, { id, name, status }]);
      }
      await Promise.all([
        ...targets.flatMap(({ id }) => [
          client.invalidateQueries({ queryKey: runKeys.calibrations(scopeKey, id) }),
          client.invalidateQueries({ queryKey: runKeys.detail(scopeKey, id) }),
        ]),
        client.invalidateQueries({ queryKey: studyKey }),
      ]);
    } finally {
      active.current = null;
      onBusyChange(false);
    }
  }

  const error = metrics.error ?? units.error ?? study.error;
  return (
    <>
      {error && (
        <LoadError
          error={error}
          onRetry={() => {
            if (metrics.error) void metrics.refetch();
            if (units.error) units.refetch();
            if (study.error) void study.refetch();
          }}
        />
      )}
      <form className="grid gap-4" onSubmit={(event) => void save(event)}>
        <fieldset className="grid min-w-0 gap-4" disabled={busy}>
          <MetricSelect
            {...field('metric_id', 'Metric')}
            metrics={opticalDensity}
            disabled={busy || !opticalDensity.length}
            placeholder="Choose an optical density metric"
            required
          />
          <div className="grid gap-2">
            <NumberField
              {...field('g_per_l_per_unit', `g/L per ${unit ?? (metric ? 'unit' : 'AU')}`)}
              required
            />
            {run.organism && <DryWeightFactorHint organism={run.organism} />}
            {factor.success && (
              <output
                htmlFor="calibration-g_per_l_per_unit"
                className="text-sm text-muted-foreground"
              >
                {unit && unit !== 'AU' ? unit : 'OD'} 10 is {dryWeightAtTen(factor.data)} g/L of dry
                weight.
              </output>
            )}
          </div>
          <TextField
            {...field('note', 'Note', noteTooLong ? 'Use 500 characters or fewer.' : undefined)}
            required
          />
          {experimentId && study.isPending && (
            <p role="status" className="text-sm text-muted-foreground">
              Loading study runs…
            </p>
          )}
          {others.length > 0 && (
            <fieldset className="grid min-w-0 gap-1">
              <legend className="text-sm font-medium">Also apply to</legend>
              {others.map(({ id, name }) => (
                <label key={id} className="flex min-h-8 items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selected.includes(id)}
                    onChange={(event) =>
                      setSelected(
                        event.target.checked
                          ? [...selected, id]
                          : selected.filter((entry) => entry !== id)
                      )
                    }
                  />
                  <span className="wrap-anywhere">{name}</span>
                </label>
              ))}
            </fieldset>
          )}
        </fieldset>
        {outcomes.length > 0 && (
          <ul aria-live="polite" className="grid gap-1 text-sm">
            {outcomes.map(({ id, name, status }) => (
              <li key={id} className="wrap-anywhere">
                <strong>{name}</strong> · {status}
              </li>
            ))}
          </ul>
        )}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
            Back
          </Button>
          <Button type="submit" disabled={busy || !metric || !factor.success || !noteValid}>
            Save calibration
          </Button>
        </DialogFooter>
      </form>
    </>
  );
}
