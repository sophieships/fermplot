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
import { quantityReviewAPI } from '@/lib/api/endpoints/quantity-review';
import {
  type QuantityCommand,
  type QuantityRead,
  type QuantitySeries,
  type QuantitySpec,
} from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { type ChangeReason, toRequiredChangeReasonPayload } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import {
  balanceMethods,
  balanceSpec,
  inputFor,
  isBalance,
  isGrowth,
  type Method,
  seriesChoices,
  seriesKey,
} from '../lib/quantity-inputs';
import { QuantityPhase } from './quantity-phase';
import { type Bounds, QuantityPlot, resolvedBounds } from './quantity-plot';
import { QuantityRepair } from './quantity-repair';
import { SeriesPicker, useStreamInputs } from './quantity-streams';

type Actions = { save: (command: QuantityCommand) => void; busy: boolean };
type Harvest = components['schemas']['HarvestTiterTemplate'];

type EditorProps = Actions & {
  initialMethod?: Method;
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
          {item.clock_gap
            ? 'An unreadable time falls in the growth window.'
            : item.budget_exceeded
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
  const [secondary, setSecondary] = useState<string>();
  const [chosen, setMethod] = useState<Method | undefined>(
    row?.spec.calculation.method ?? props.initialMethod
  );
  const query = useQuery({
    queryKey: runKeys.quantityInputs(scopeKey, runId, dataRevision, catalogFingerprint, suspect),
    queryFn: ({ signal }) => quantityReviewAPI.quantityInputs(runId, suspect, { signal }),
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (query.isPending) return <Skeleton className="h-24" />;
  if (query.data.data_revision !== dataRevision)
    return <div role="alert">The run changed. Refresh before choosing a window.</div>;
  const signal = seriesChoices(query.data.series, 'rate:v1').selected;
  const method =
    chosen ??
    (signal?.quantity_kind === 'concentration' && !signal.log_rate
      ? 'growth_rate_on_amounts:v1'
      : 'rate:v1');
  const growth = isGrowth(method);
  const harvest = method === 'event_value:v1';
  const { selected, choices } = seriesChoices(query.data.series, method, row, selection);
  const pair =
    method === 'yield:v1' || method === 'specific_rate:v1' || method === 'mean_specific_rate:v1';
  const other =
    selected && pair
      ? seriesChoices(query.data.series, method, row, secondary, selected)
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
              setMethod(e.target.value as Method);
              setSelection(undefined);
              setSecondary(undefined);
            }}
          >
            <option value="rate:v1">Log-linear rate of the signal</option>
            {balanceMethods.map((m) => (
              <option key={m} value={m}>
                {m === 'yield:v1' ? 'Yield on substrate' : METHOD_LABELS[m]}
              </option>
            ))}
            <option value="event_value:v1">Final titer at harvest</option>
            <option value="last:v1">Last observation</option>
            <option value="max:v1">Maximum</option>
            <option value="min:v1">Minimum</option>
            <option value="sample_mean:v1">Mean of observations</option>
          </select>
        </label>
        <SeriesPicker
          label={
            growth
              ? 'Biomass series'
              : harvest || method === 'volumetric_productivity:v1'
                ? 'Product concentration'
                : method === 'yield:v1'
                  ? 'Formed concentration'
                  : isBalance(method)
                    ? 'Species concentration'
                    : 'Series'
          }
          choices={choices}
          selected={selected}
          onChange={(key) => {
            setSelection(key);
            setSecondary(undefined);
          }}
        />
        {other && (
          <SeriesPicker
            label={method === 'yield:v1' ? 'Substrate concentration' : 'Biomass concentration'}
            {...other}
            onChange={setSecondary}
          />
        )}
        <Label>
          <Checkbox checked={suspect} onCheckedChange={(v) => setSuspect(v === true)} />
          Include suspect readings
        </Label>
      </div>
      {(!choices.length || (other && !other.choices.length)) && (
        <div role="alert">
          No approved series for this quantity. Check metric mappings and units.
        </div>
      )}
      {selected && (!pair || other?.selected) && (
        <QuantityForm
          key={
            method +
            seriesKey(selected) +
            (other?.selected ? seriesKey(other.selected) : '') +
            suspect
          }
          series={query.data.series}
          inoculation={query.data.inoculation_hours}
          method={method}
          harvest={query.data.harvest_titer}
          {...props}
          item={selected}
          partner={other?.selected}
          suspect={suspect}
        />
      )}
    </fieldset>
  );
}

function QuantityForm({
  series,
  inoculation,
  method,
  harvest,
  partner,
  item,
  suspect,
  row,
  runId,
  save,
  busy,
  dataRevision,
}: EditorProps & {
  series: QuantitySeries[];
  inoculation: number | null;
  item: QuantitySeries;
  partner?: QuantitySeries;
  suspect: boolean;
  method: Method;
  harvest: Harvest;
}) {
  const growth = isGrowth(method);
  const titer = method === 'event_value:v1';
  const closingOnly = method === 'net_formation:v1';
  const fixed =
    titer || method === 'volumetric_productivity:v1' || (closingOnly && inoculation == null);
  const streams = useStreamInputs(series, method, runId, item, partner, row);
  const params = row?.spec.schema_version === 2 ? row.spec.calculation.parameters : null;
  const [gap, setGap] = useState(params ? String(params.max_bracket_gap_hours) : '');
  const [direction, setDirection] = useState<'formation' | 'consumption'>(
    params && 'direction' in params && params.direction === 'consumption'
      ? 'consumption'
      : 'formation'
  );
  const [variant, setVariant] = useState<'final_pre_harvest' | 'culture_average'>(
    params && 'variant' in params && params.variant === 'final_pre_harvest'
      ? 'final_pre_harvest'
      : 'culture_average'
  );
  const savedWindow = row?.spec.selection.window;
  const [phaseId, setPhaseId] = useState(
    !closingOnly &&
      savedWindow?.kind === 'phase' &&
      savedWindow.phase.policy === 'explicit_per_run:v1'
      ? savedWindow.phase.bindings[0].phase_id
      : ''
  );
  const [all, setAll] = useState(
    fixed || (!growth && !phaseId && row?.spec.selection.window.kind !== 'interval')
  );
  const [entered, setBounds] = useState<Bounds>(() => initialBounds(item, row));
  const bounds: Bounds = closingOnly ? [String(inoculation ?? ''), entered[1]] : entered;
  const [name, setName] = useState(
    row?.name ??
      (method === 'rate:v1'
        ? `Log-linear rate of ${item.name}`.slice(0, 100)
        : titer
          ? harvest.label
          : METHOD_LABELS[method])
  );
  const reason = useReason();
  const preview = useMutation({
    mutationFn: (spec: QuantitySpec) => quantityReviewAPI.previewQuantity(runId, spec),
  });
  const [start, end] = bounds.map(Number);
  const valid =
    !!phaseId || (bounds.every((v) => v.trim() && Number.isFinite(Number(v))) && end > start);
  const rate = item.log_rate;
  const quality: ('good' | 'suspect')[] = suspect ? ['good', 'suspect'] : ['good'];
  const input = inputFor(item, runId);
  const output = { unit_id: item.unit_id };
  const window = phaseId
    ? {
        kind: 'phase' as const,
        phase: {
          policy: 'explicit_per_run:v1' as const,
          bindings: [{ run_id: runId, phase_id: phaseId }],
        },
      }
    : { kind: 'interval' as const, start_hours: start, end_hours: end };
  let spec: QuantitySpec | null = null;
  if (isBalance(method)) {
    if (streams.ready && (all || valid))
      spec = balanceSpec(
        method,
        runId,
        item,
        partner,
        { quality, window: all ? { kind: 'all' } : window },
        gap,
        direction,
        variant,
        streams.inputs
      );
  } else if (method === 'event_value:v1') {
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
  } else if (
    (method === 'last:v1' ||
      method === 'min:v1' ||
      method === 'max:v1' ||
      method === 'sample_mean:v1') &&
    (all || valid)
  ) {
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
      selection: { unit_id: item.unit_id, suggested: growth && !phaseId ? item.suggested : null },
    };
    if (!row) save({ action: 'declare', ...definition });
    else if (reason.payload)
      save({ action: 'edit', ...definition, current_job_id: row.job_id, ...reason.payload });
  }
  const plotBounds: Bounds =
    reviewed && (all || phaseId || closingOnly)
      ? resolvedBounds(reviewed.value, method === 'yield:v1' ? 'formed_concentration' : null)
      : all
        ? ['', '']
        : bounds;
  function selectWindow(next: Bounds) {
    setPhaseId('');
    setAll(false);
    setBounds(next);
  }
  return (
    <>
      <QuantityPlot
        series={item}
        alignWith={partner}
        fixedStart={closingOnly ? inoculation : null}
        bounds={plotBounds}
        onChange={fixed ? undefined : selectWindow}
      />
      {partner && (
        <QuantityPlot
          series={partner}
          alignWith={item}
          bounds={plotBounds}
          onChange={selectWindow}
        />
      )}
      <div className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">
          Name
          <Input maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {streams.controls}
        {isBalance(method) && (
          <label className="grid gap-1 text-sm">
            Maximum gap (h)
            <Input
              type="number"
              min="0"
              step="any"
              className="w-32"
              required
              value={gap}
              onChange={(e) => setGap(e.target.value)}
            />
          </label>
        )}
        {(method === 'specific_rate:v1' || method === 'mean_specific_rate:v1') && (
          <label className="grid gap-1 text-sm">
            Direction
            <select
              className="h-9 rounded-md border bg-background px-2"
              value={direction}
              onChange={(e) =>
                setDirection(e.target.value === 'formation' ? 'formation' : 'consumption')
              }
            >
              <option value="formation">Formation</option>
              <option value="consumption">Consumption</option>
            </select>
          </label>
        )}
        {method === 'volumetric_productivity:v1' && (
          <label className="grid gap-1 text-sm">
            Volume basis
            <select
              className="h-9 rounded-md border bg-background px-2"
              value={variant}
              onChange={(e) =>
                setVariant(
                  e.target.value === 'culture_average' ? 'culture_average' : 'final_pre_harvest'
                )
              }
            >
              <option value="culture_average">Culture average</option>
              <option value="final_pre_harvest">Final pre-harvest</option>
            </select>
          </label>
        )}
        {!fixed && !closingOnly && (
          <QuantityPhase
            runId={runId}
            revision={dataRevision}
            phaseId={phaseId}
            onSelect={(id, next) => {
              setPhaseId(id);
              setAll(false);
              setBounds(next);
            }}
          />
        )}
        {!growth && !fixed && !phaseId && (
          <Label>
            <Checkbox checked={all} onCheckedChange={(v) => setAll(v === true)} />
            All readings
          </Label>
        )}
        {!fixed &&
          !phaseId &&
          !all &&
          (['Start (h)', 'End (h)'] as const).map((label, i) =>
            closingOnly && i === 0 ? null : (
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
            )
          )}
        {growth && (
          <Button
            variant="outline"
            disabled={!item.suggested}
            onClick={() => {
              setPhaseId('');
              setBounds(initialBounds(item));
            }}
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
      {method === 'rate:v1' && !rate && (
        <div role="alert">
          No log-linear rate is approved for this series and unit. Check the catalog plan.
          {item.quantity_kind === 'concentration' &&
            ' For a volume correction, choose growth rate on amounts.'}
        </div>
      )}
      {isBalance(method) && !gap && (
        <div role="status">
          Enter the longest gap allowed between readings to preview the balance.
        </div>
      )}
      {row && reason.fields}
      {preview.isError && <div role="alert">{getApiErrorMessage(preview.error)}</div>}
      {reviewed && reviewed.data_revision !== dataRevision && (
        <div role="alert">The run changed. Refresh before saving.</div>
      )}
      {reviewed && reviewed.data_revision === dataRevision && (
        <>
          <QuantityResult value={reviewed.value} />
          <QuantityRepair runId={runId} value={reviewed.value} />
        </>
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
