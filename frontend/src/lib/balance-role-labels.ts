import type { BalanceRoleOption } from '@/lib/api/endpoints/balance-methods';

export type BalanceRole = BalanceRoleOption['role'];

export const BALANCE_ROLE_LABELS: Record<BalanceRole, string> = {
  volume: 'Volume',
  sampled_volume: 'Sampled volume',
  concentration: 'Concentration',
  delivered: 'Delivered',
  formed_concentration: 'Formed concentration',
  formed_optical_density: 'Formed optical density',
  formed_delivered: 'Formed delivered',
  consumed_concentration: 'Consumed concentration',
  consumed_delivered: 'Consumed delivered',
  vessel_mass: 'Vessel mass',
  density: 'Density',
  mass_removed: 'Mass removed',
  oxygen_uptake: 'Oxygen uptake',
  carbon_dioxide_release: 'Carbon dioxide release',
  species: 'Species',
  biomass: 'Biomass',
};

export function isBalanceRole(key: string): key is BalanceRole {
  return Object.hasOwn(BALANCE_ROLE_LABELS, key);
}
