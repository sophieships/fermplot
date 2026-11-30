import type { QuantityKind } from '@/lib/validation/metrics.schema';

export const QUANTITY_KIND_LABELS: Record<QuantityKind, string> = {
  concentration: 'Concentration',
  amount_in_vessel: 'Amount in vessel',
  cumulative_amount_delivered: 'Cumulative amount delivered',
  cumulative_amount_removed: 'Cumulative amount removed',
  cumulative_net_gas_exchange: 'Cumulative net gas exchange',
  inlet_gas_fraction: 'Inlet gas fraction',
  outlet_gas_fraction: 'Outlet gas fraction',
  volumetric_consumption_rate: 'Volumetric consumption rate',
  volumetric_evolution_rate: 'Volumetric evolution rate',
  vessel_consumption_rate: 'Vessel consumption rate',
  vessel_evolution_rate: 'Vessel evolution rate',
  optical_density: 'Optical density',
  volume: 'Volume',
  cumulative_volume_withdrawn: 'Cumulative volume withdrawn',
  vessel_mass: 'Vessel mass',
  bottle_mass: 'Bottle mass',
  density: 'Density',
  cumulative_mass_delivered: 'Cumulative mass delivered',
  cumulative_volume_delivered: 'Cumulative volume delivered',
};

const SPECIES_KINDS: ReadonlySet<QuantityKind> = new Set([
  'concentration',
  'amount_in_vessel',
  'cumulative_amount_delivered',
  'cumulative_amount_removed',
  'cumulative_net_gas_exchange',
  'inlet_gas_fraction',
  'outlet_gas_fraction',
  'volumetric_consumption_rate',
  'volumetric_evolution_rate',
  'vessel_consumption_rate',
  'vessel_evolution_rate',
  'optical_density',
]);

export function takesSpecies(kind: QuantityKind | ''): boolean {
  return kind !== '' && SPECIES_KINDS.has(kind);
}
