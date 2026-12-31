import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { quantityReviewAPI } from '@/lib/api/endpoints/quantity-review';
import type { QuantityRead } from '@/lib/api/endpoints/runs';
import { operand } from '@/lib/quantity-formula';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import {
  balanceMethods,
  isBalance,
  isGrowth,
  type Method,
  seriesChoices,
  seriesKey,
} from '../lib/quantity-inputs';
import { type Actions, QuantityForm } from './quantity-form';
import { SeriesPicker } from './quantity-streams';

type EditorProps = Actions & {
  quantities: QuantityRead[];
  initialMethod?: Method;
  runId: string;
  row?: QuantityRead;
  dataRevision: DataRevision;
  catalogFingerprint: string;
};

export function QuantityEditor(props: EditorProps) {
  const { runId, dataRevision, catalogFingerprint, row } = props;
  const { scopeKey } = useCurrentUser();
  const [suspect, setSuspect] = useState(row?.spec.selection.quality.includes('suspect') ?? false);
  const [copy, setCopy] = useState<QuantityRead>();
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
  const quantities = props.quantities.flatMap((q) =>
    q.spec.schema_version === 1
      ? operand(q.name, q.spec).map((definition) => ({ q, definition }))
      : []
  );
  const signal = seriesChoices(query.data.series, 'rate:v1').selected;
  const method =
    chosen ??
    (signal?.quantity_kind === 'concentration' && !signal.log_rate
      ? 'growth_rate_on_amounts:v1'
      : 'rate:v1');
  const growth = isGrowth(method);
  const harvest = method === 'event_value:v1';
  const { selected, choices } = seriesChoices(query.data.series, method, copy ?? row, selection);
  const pair =
    method === 'yield:v1' || method === 'specific_rate:v1' || method === 'mean_specific_rate:v1';
  const other =
    selected && pair
      ? seriesChoices(query.data.series, method, row, secondary, selected)
      : undefined;
  return (
    <fieldset disabled={props.busy} className="space-y-3">
      {quantities.length > 0 && (
        <label className="grid gap-1 text-sm">
          Copy a quantity definition
          <select
            className="h-9 rounded-md border bg-background px-2"
            value={copy?.id ?? ''}
            onChange={(e) => {
              const q = quantities.find(({ q }) => q.id === e.target.value)?.q;
              if (!q) return;
              setCopy(q);
              setMethod(q.spec.calculation.method);
              setSelection(undefined);
              setSuspect(q.spec.selection.quality.includes('suspect'));
            }}
          >
            <option disabled value="">
              Choose a number
            </option>
            {quantities.map(({ q }) => (
              <option value={q.id} key={q.id}>
                {q.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="flex flex-wrap items-center gap-4">
        <label className="grid gap-1 text-sm">
          Quantity
          <select
            className="h-9 rounded-md border bg-background px-2"
            value={method}
            onChange={(e) => {
              setCopy(undefined);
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
            setCopy(undefined);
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
            suspect +
            (copy?.id ?? '')
          }
          series={query.data.series}
          inoculation={query.data.inoculation_hours}
          copy={copy}
          changes={props.quantities.flatMap((q) =>
            q.spec.schema_version === 1 ? operand(q.name, q.spec, true) : []
          )}
          operands={quantities.map(({ definition }) => definition)}
          units={query.data.calculation_units ?? {}}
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
