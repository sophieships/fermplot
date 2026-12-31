import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { QuantityResult } from '@/components/quantity-result';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import {
  type QuantityCommand,
  type QuantityRead,
  type QuantitySeries,
  type QuantitySpec,
  runsAPI,
} from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { type ChangeReason, toRequiredChangeReasonPayload } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type Bounds, QuantityPlot } from './quantity-plot';

type Actions = { save: (command: QuantityCommand) => void; busy: boolean };
type ScalarMethod = QuantitySpec['calculation']['method'];
type Harvest = components['schemas']['HarvestTiterTemplate'];

type EditorProps = Actions & {
  initialMethod?: ScalarMethod;
  runId: string;
  row?: QuantityRead;
  dataRevision: DataRevision;
  catalogFingerprint: string;
};

function useReason() {
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  return {
    fields: (
      <ChangeReasonField
        reason={reason}
        note={note}
        onReasonChange={setReason}
        onNoteChange={setNote}
        required
      />
    ),
    payload: toRequiredChangeReasonPayload({ change_reason: reason, change_reason_note: note }),
  };
}

export function QuantityRemoval({ row, save, busy }: Actions & { row: QuantityRead }) {
  const reason = useReason();
  return (
    <div className="space-y-3">
      <h3 className="font-medium">Remove {row.name}?</h3>
      {reason.fields}
      <Button
        variant="destructive"
        size="sm"
        disabled={busy || !reason.payload}
        onClick={() =>
          reason.payload &&
          save({ action: 'remove', current_job_id: row.job_id, ...reason.payload })
        }
      >
        Remove quantity
      </Button>
    </div>
  );
}

function seriesKey(item: QuantitySeries) {
  return [item.metric_id, item.acquisition.id, item.unit_id, item.assay_method].join('/');
}

function seriesLabel(item: QuantitySeries) {
  return [
    item.name,
    item.unit,
    item.acquisition.channel_label ||
      item.acquisition.instrument_label ||
      item.acquisition.source_kind,
    item.assay_method,
  ]
    .filter(Boolean)
    .join(' · ');
}

function isBiomass(item: QuantitySeries) {
  return (
    item.quantity_kind === 'optical_density' ||
    (item.quantity_kind === 'concentration' &&
      (item.species === 'biomass' || item.species === 'viable_cells'))
  );
}

function inputFor(item: QuantitySeries, runId: string): QuantitySpec['input'] {
  return {
    metric_id: item.metric_id,
    source_kind: item.acquisition.source_kind === 'assay' ? 'assay_results' : 'measurements',
    assay_method: item.assay_method,
    acquisition_selection: {
      policy: 'explicit_per_run:v1',
      bindings: [{ run_id: runId, acquisition_id: item.acquisition.id }],
    },
  };
}

function GrowthSuggestion({ item }: { item: QuantitySeries }) {
  const window = item.suggested;
  return (
    <div className="text-sm" role="status">
      {window ? (
        <>
          Steepest qualifying window for {item.name} · {window.start_hours} to {window.end_hours} h
          {item.starts_at_first_reading && (
            <div>Window starts at the first reading and may include lag.</div>
          )}
        </>
      ) : (
        <>
          {item.budget_exceeded
            ? 'Series too long and noisy to search for a window.'
            : 'No exponential window found.'}{' '}
          Enter a window or drag across the plot.
        </>
      )}
      {item.nonpositive_excluded > 0 && (
        <div>Nonpositive readings excluded from the search · {item.nonpositive_excluded}</div>
      )}
      {item.od_valid_max != null && (
        <div>
          Optical density exceeds the declared maximum of {item.od_valid_max} {item.unit}.
        </div>
      )}
    </div>
  );
}

function initialBounds(item: QuantitySeries, row?: QuantityRead): Bounds {
  const window = row?.spec.selection.window ?? item.suggested;
  return window?.kind === 'interval'
    ? [String(window.start_hours), String(window.end_hours)]
    : ['', ''];
}

export function QuantityEditor(props: EditorProps) {
  const { runId, dataRevision, catalogFingerprint, row } = props;
  const { scopeKey } = useCurrentUser();
  const [suspect, setSuspect] = useState(row?.spec.selection.quality.includes('suspect') ?? false);
  const [selection, setSelection] = useState<string>();
  const [method, setMethod] = useState<ScalarMethod>(
    row?.spec.calculation.method ?? props.initialMethod ?? 'rate:v1'
  );
  const growth = method === 'rate:v1';
  const harvest = method === 'event_value:v1';
  const query = useQuery({
    queryKey: runKeys.quantityInputs(scopeKey, runId, dataRevision, catalogFingerprint, suspect),
    queryFn: ({ signal }) => runsAPI.quantityInputs(runId, suspect, { signal }),
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (query.isPending) return <Skeleton className="h-24" />;
  if (query.data.data_revision !== dataRevision)
    return <div role="alert">The run changed. Refresh before choosing a window.</div>;
  const choices = query.data.series.filter((item) =>
    growth
      ? isBiomass(item)
      : !harvest || (item.harvest_titer && item.quantity_kind === 'concentration')
  );
  const bound = row?.spec.input.acquisition_selection;
  const current = bound?.policy === 'explicit_per_run:v1' ? bound.bindings[0].acquisition_id : null;
  const selected = selection
    ? choices.find((item) => seriesKey(item) === selection)
    : current
      ? choices.find(
          (item) =>
            item.acquisition.id === current &&
            item.metric_id === row?.spec.input.metric_id &&
            item.assay_method === row.spec.input.assay_method
        )
      : choices.length === 1
        ? choices[0]
        : undefined;
  return (
    <fieldset disabled={props.busy} className="space-y-3">
      <div className="flex flex-wrap items-center gap-4">
        <label className="grid gap-1 text-sm">
          Quantity
          <select
            className="h-9 rounded-md border bg-background px-2"
            value={method}
            onChange={(e) => {
              setMethod(e.target.value as ScalarMethod);
              setSelection(undefined);
            }}
          >
            <option value="rate:v1">Growth rate</option>
            <option value="event_value:v1">Final titer at harvest</option>
            <option value="last:v1">Last observation</option>
            <option value="max:v1">Maximum</option>
            <option value="min:v1">Minimum</option>
            <option value="sample_mean:v1">Mean of observations</option>
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          {growth ? 'Biomass series' : harvest ? 'Product concentration' : 'Series'}
          <select
            className="h-9 rounded-md border bg-background px-2"
            value={selected ? seriesKey(selected) : ''}
            onChange={(e) => setSelection(e.target.value)}
          >
            <option value="" disabled>
              Choose a series
            </option>
            {choices.map((item) => (
              <option key={seriesKey(item)} value={seriesKey(item)}>
                {seriesLabel(item)}
              </option>
            ))}
          </select>
        </label>
        <Label>
          <Checkbox checked={suspect} onCheckedChange={(v) => setSuspect(v === true)} />
          Include suspect readings
        </Label>
      </div>
      {!choices.length && (
        <div role="alert">
          No approved series for this quantity. Check metric mappings and units.
        </div>
      )}
      {selected && (
        <QuantityForm
          key={method + seriesKey(selected) + suspect}
          method={method}
          harvest={query.data.harvest_titer}
          {...props}
          item={selected}
          suspect={suspect}
        />
      )}
    </fieldset>
  );
}

function QuantityForm({
  method,
  harvest,
  item,
  suspect,
  row,
  runId,
  save,
  busy,
  dataRevision,
}: EditorProps & {
  item: QuantitySeries;
  suspect: boolean;
  method: ScalarMethod;
  harvest: Harvest;
}) {
  const growth = method === 'rate:v1';
  const titer = method === 'event_value:v1';
  const [all, setAll] = useState(!growth && row?.spec.selection.window.kind !== 'interval');
  const [bounds, setBounds] = useState<Bounds>(() => initialBounds(item, row));
  const [name, setName] = useState(
    row?.name ?? (growth ? 'Growth rate' : titer ? harvest.label : METHOD_LABELS[method])
  );
  const reason = useReason();
  const preview = useMutation({
    mutationFn: (spec: QuantitySpec) => runsAPI.previewQuantity(runId, spec),
  });
  const [start, end] = bounds.map(Number);
  const valid = bounds.every((v) => v.trim() && Number.isFinite(Number(v))) && end > start;
  const rate = item.log_rate;
  const quality: ('good' | 'suspect')[] = suspect ? ['good', 'suspect'] : ['good'];
  const input = inputFor(item, runId);
  const output = { unit_id: item.unit_id };
  const window = { kind: 'interval' as const, start_hours: start, end_hours: end };
  let spec: QuantitySpec | null = null;
  if (method === 'event_value:v1') {
    spec = {
      schema_version: 1,
      input: { ...input, titer_basis: harvest.titer_basis },
      selection: { quality, window: harvest.window },
      calculation: {
        method: harvest.method,
        parameters: {
          selection: harvest.selection,
          tolerance_hours: item.event_tolerance_hours,
          tolerance_rule: harvest.tolerance_rule,
        },
      },
      output,
    };
  } else if (method === 'rate:v1') {
    if (rate && valid)
      spec = {
        schema_version: 1,
        input,
        selection: { quality, window },
        calculation: { method, parameters: { fit: 'log_linear', input_basis: rate.input_basis } },
        output: { unit_id: rate.output_unit_id },
      };
  } else if (all || valid) {
    spec = {
      schema_version: 1,
      input,
      selection: { quality, window: all ? { kind: 'all' } : window },
      calculation: { method },
      output,
    };
  }
  const reviewed =
    preview.data && JSON.stringify(preview.variables) === JSON.stringify(spec)
      ? preview.data
      : null;
  function submit() {
    if (!spec || !reviewed || reviewed.data_revision !== dataRevision) return;
    const definition = {
      spec,
      name,
      review: reviewed.review,
      selection: { unit_id: item.unit_id, suggested: growth ? item.suggested : null },
    };
    if (!row) save({ action: 'declare', ...definition });
    else if (reason.payload)
      save({ action: 'edit', ...definition, current_job_id: row.job_id, ...reason.payload });
  }
  return (
    <>
      <QuantityPlot
        series={item}
        bounds={all ? ['', ''] : bounds}
        onChange={
          titer
            ? undefined
            : (next) => {
                setAll(false);
                setBounds(next);
              }
        }
      />
      <div className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">
          Name
          <Input maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {!growth && !titer && (
          <Label>
            <Checkbox checked={all} onCheckedChange={(v) => setAll(v === true)} />
            All readings
          </Label>
        )}
        {!titer &&
          !all &&
          (['Start (h)', 'End (h)'] as const).map((label, i) => (
            <label key={label} className="grid gap-1 text-sm">
              {label}
              <Input
                type="number"
                step="any"
                className="w-32"
                value={bounds[i]}
                onChange={(e) =>
                  setBounds(i === 0 ? [e.target.value, bounds[1]] : [bounds[0], e.target.value])
                }
              />
            </label>
          ))}
        {growth && (
          <Button
            variant="outline"
            disabled={!item.suggested}
            onClick={() => setBounds(initialBounds(item))}
          >
            Suggest window
          </Button>
        )}
      </div>
      {titer && (
        <div className="text-sm">
          Last reading at or before final harvest, within {item.event_tolerance_hours} h
        </div>
      )}
      {growth && <GrowthSuggestion item={item} />}
      {growth && !rate && (
        <div role="alert">
          No log-linear rate is approved for this series and unit. Check the catalog plan.
        </div>
      )}
      {row && reason.fields}
      {preview.isError && <div role="alert">{getApiErrorMessage(preview.error)}</div>}
      {reviewed && reviewed.data_revision !== dataRevision && (
        <div role="alert">The run changed. Refresh before saving.</div>
      )}
      {reviewed && reviewed.data_revision === dataRevision && (
        <QuantityResult value={reviewed.value} />
      )}
      <div className="flex gap-2">
        <Button
          variant={reviewed ? 'outline' : 'default'}
          disabled={!spec || preview.isPending}
          onClick={() => spec && preview.mutate(spec)}
        >
          Preview
        </Button>
        {reviewed && (
          <Button
            disabled={
              !name.trim() ||
              busy ||
              reviewed.data_revision !== dataRevision ||
              Boolean(row && !reason.payload)
            }
            onClick={submit}
          >
            Save quantity
          </Button>
        )}
      </div>
    </>
  );
}
