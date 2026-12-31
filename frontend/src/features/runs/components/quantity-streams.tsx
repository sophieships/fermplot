import { type ReactElement, useState } from 'react';
import type { QuantityRead, QuantitySeries } from '@/lib/api/endpoints/runs';
import { balanceRoleLabel } from '@/lib/balance-role-labels';
import {
  inputFor,
  isBalance,
  type Method,
  selectedSeries,
  seriesKey,
  seriesLabel,
} from '../lib/quantity-inputs';

export function SeriesPicker({
  label,
  choices,
  runOption,
  useRun,
  selected,
  onChange,
}: {
  label: string;
  runOption?: string;
  useRun?: boolean;
  choices: QuantitySeries[];
  selected: QuantitySeries | undefined;
  onChange: (key: string) => void;
}) {
  return (
    <label className="grid min-w-0 max-w-full gap-1 text-sm">
      {label}
      <select
        className="h-9 min-w-0 max-w-full rounded-md border bg-background px-2"
        value={selected ? seriesKey(selected) : useRun ? 'run' : ''}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="" disabled>
          Choose a series
        </option>
        {runOption && <option value="run">{runOption}</option>}
        {choices.map((item) => (
          <option key={seriesKey(item)} value={seriesKey(item)}>
            {seriesLabel(item)}
          </option>
        ))}
      </select>
    </label>
  );
}

export function useStreamInputs(
  series: QuantitySeries[],
  method: Method,
  runId: string,
  item: QuantitySeries,
  partner?: QuantitySeries,
  row?: QuantityRead
) {
  const [keys, setKeys] = useState<Record<string, string>>({});
  const saved =
    row?.spec.schema_version === 2 && row.spec.calculation.method === method ? row.spec.inputs : {};
  const inputs: Record<string, ReturnType<typeof inputFor>> = {};
  const controls: ReactElement[] = [];
  let ready = true;
  function offer(role: string, target?: QuantitySeries) {
    const choices = series.filter((s) =>
      target
        ? s.quantity_kind === 'cumulative_amount_delivered' && s.species === target.species
        : s.quantity_kind === 'cumulative_volume_withdrawn'
    );
    if (!choices.length && !saved[role]) return;
    const selected = selectedSeries(choices, keys[role], saved[role]);
    if (selected) inputs[role] = inputFor(selected, runId);
    else if (keys[role] !== 'run') ready = false;
    controls.push(
      <SeriesPicker
        key={role}
        label={balanceRoleLabel(role)}
        choices={choices}
        selected={selected}
        runOption={target ? 'Use run feeds and additions only' : 'Use run samples only'}
        useRun={keys[role] === 'run'}
        onChange={(key) => setKeys({ ...keys, [role]: key })}
      />
    );
  }
  if (isBalance(method)) {
    offer('sampled_volume');
    if (method === 'yield:v1' && partner) {
      offer('formed_delivered', item);
      offer('consumed_delivered', partner);
    } else if (method !== 'growth_rate_on_amounts:v1') offer('delivered', item);
  }
  return { inputs, controls, ready };
}
