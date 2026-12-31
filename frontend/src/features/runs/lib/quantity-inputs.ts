import type { QuantityRead, QuantitySeries, QuantitySpec } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';

export type Method = QuantitySpec['calculation']['method'];
type BalanceMethod =
  | 'growth_rate_on_amounts:v1'
  | 'net_formation:v1'
  | 'volumetric_productivity:v1'
  | 'yield:v1'
  | 'specific_rate:v1'
  | 'mean_specific_rate:v1';
export const balanceMethods: BalanceMethod[] = [
  'growth_rate_on_amounts:v1',
  'yield:v1',
  'volumetric_productivity:v1',
  'specific_rate:v1',
  'mean_specific_rate:v1',
  'net_formation:v1',
];
export function isBalance(method: Method): method is BalanceMethod {
  return balanceMethods.some((value) => value === method);
}

export function isGrowth(method: Method) {
  return method === 'rate:v1' || method === 'growth_rate_on_amounts:v1';
}

export function seriesKey(item: QuantitySeries) {
  return [item.metric_id, item.acquisition.id, item.unit_id, item.assay_method].join('/');
}
export function seriesLabel(item: QuantitySeries) {
  const a = item.acquisition;
  return [
    item.name,
    item.unit,
    a.channel_label || a.instrument_label || a.source_kind,
    a.technical_replicate_label,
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
export function inputFor(item: QuantitySeries, runId: string) {
  return {
    metric_id: item.metric_id,
    source_kind: item.acquisition.source_kind === 'assay' ? 'assay_results' : 'measurements',
    assay_method: item.assay_method,
    acquisition_selection: {
      policy: 'explicit_per_run:v1',
      bindings: [{ run_id: runId, acquisition_id: item.acquisition.id }],
    },
  } satisfies components['schemas']['SpecInput-Input'];
}
export function seriesChoices(
  series: QuantitySeries[],
  method: Method,
  row?: QuantityRead,
  key?: string,
  primary?: QuantitySeries
) {
  const secondary = !!primary;
  const yieldMethod = method === 'yield:v1';
  const specific = method === 'specific_rate:v1' || method === 'mean_specific_rate:v1';
  const biomass = isGrowth(method) || (secondary && specific);
  const concentration = isBalance(method) || method === 'event_value:v1';
  const choices = series.filter((item) => {
    if (method === 'rate:v1') return isBiomass(item);
    if (method === 'event_value:v1')
      return item.harvest_titer && item.quantity_kind === 'concentration';
    if (!concentration) return true;
    if (item.quantity_kind !== 'concentration' || !item.species) return false;
    if (biomass) return isBiomass(item);
    if (secondary) return primary.species !== item.species;
    return yieldMethod || method === 'net_formation:v1' || !isBiomass(item);
  });
  const preferred =
    biomass || !concentration || method === 'event_value:v1'
      ? choices
      : secondary
        ? choices.filter((s) => !isBiomass(s) && !s.harvest_titer && s.species !== 'product')
        : choices.filter((s) => s.harvest_titer || s.species === 'product');
  const role = yieldMethod
    ? secondary
      ? 'consumed_concentration'
      : 'formed_concentration'
    : specific
      ? secondary
        ? 'biomass'
        : 'species'
      : 'concentration';
  const saved = row?.spec.calculation.method === method ? row.spec : undefined;
  const input = saved?.schema_version === 2 ? saved.inputs[role] : saved?.input;
  return { choices, selected: selectedSeries(choices, key, input, preferred) };
}

export function selectedSeries(
  choices: QuantitySeries[],
  key: string | undefined,
  input?: components['schemas']['SpecInput-Output'],
  preferred: QuantitySeries[] = []
) {
  const bound = input?.acquisition_selection;
  const acquisition =
    bound?.policy === 'explicit_per_run:v1' ? bound.bindings[0].acquisition_id : null;
  const matches = key
    ? choices.filter((item) => seriesKey(item) === key)
    : input
      ? choices.filter(
          (item) =>
            item.metric_id === input.metric_id &&
            item.assay_method === input.assay_method &&
            (!acquisition || item.acquisition.id === acquisition)
        )
      : preferred;
  return matches.length === 1 ? matches[0] : undefined;
}

export function balanceSpec(
  method: BalanceMethod,
  runId: string,
  item: QuantitySeries,
  partner: QuantitySeries | undefined,
  selection: components['schemas']['BalanceSelection-Input'],
  gap: string,
  direction: 'consumption' | 'formation',
  variant: 'final_pre_harvest' | 'culture_average',
  streams: Record<string, ReturnType<typeof inputFor>>
): QuantitySpec | null {
  if (!gap.trim() || !Number.isFinite(Number(gap)) || Number(gap) < 0) return null;
  const parameters = { max_bracket_gap_hours: Number(gap) };
  const common = { schema_version: 2 as const, selection };
  const primary = inputFor(item, runId);
  const inputs = { concentration: primary, ...streams };
  if (method === 'volumetric_productivity:v1')
    return { ...common, inputs, calculation: { method, parameters: { ...parameters, variant } } };
  if (method === 'growth_rate_on_amounts:v1' || method === 'net_formation:v1')
    return { ...common, inputs, calculation: { method, parameters } };
  if (!partner) return null;
  const secondary = inputFor(partner, runId);
  if (method === 'yield:v1')
    return {
      ...common,
      inputs: { formed_concentration: primary, consumed_concentration: secondary, ...streams },
      calculation: { method, parameters },
    };
  return {
    ...common,
    inputs: { species: primary, biomass: secondary, ...streams },
    calculation: { method, parameters: { ...parameters, direction } },
  };
}
