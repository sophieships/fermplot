import type { BalanceRoleOption, EntryRoleOption } from '@/lib/api/endpoints/balance-methods';
import type { Species } from '@/lib/api/endpoints/species';
import type { components } from '@/lib/api/generated/openapi';
import { humanizeCode } from '@/lib/status';

export type BalanceRole = BalanceRoleOption['role'];
export type EntryRole = EntryRoleOption['role'];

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
  oxygen_uptake: 'Oxygen uptake',
  carbon_dioxide_release: 'Carbon dioxide release',
  species: 'Species',
  biomass: 'Biomass',
};

export function isBalanceRole(key: string): key is BalanceRole {
  return Object.hasOwn(BALANCE_ROLE_LABELS, key);
}

export const ENTRY_ROLE_LABELS: Record<EntryRole, string> = {
  concentration: BALANCE_ROLE_LABELS.concentration,
  optical_density: 'Optical density',
  delivered: BALANCE_ROLE_LABELS.delivered,
  removed: 'Removed',
};

export function closureEntryKey(key: string) {
  const match = /^species\.(\d+)(?:\.(\w+))?$/.exec(key);
  if (!match) return;
  const [, index, role] = match;
  if (role && !Object.hasOwn(ENTRY_ROLE_LABELS, role)) return;
  return { index: Number(index), role: role as EntryRole | undefined };
}

export function balanceRoleLabel(key: string, speciesNames: readonly (string | undefined)[] = []) {
  if (isBalanceRole(key)) return BALANCE_ROLE_LABELS[key];
  if (key === 'partial_harvest' || key === 'final_harvest' || key === 'operation_mode')
    return humanizeCode(key);
  if (key === 'liquid_outflow') return 'Liquid outflow';
  if (key === 'carbon_dioxide') return 'Carbon dioxide';
  if (key === 'oxygen') return 'Oxygen';
  const solution = solutionInputName(key);
  if (solution) return solution;
  const entry = closureEntryKey(key);
  if (!entry) return key;
  const name = speciesNames[entry.index] ?? `Entry ${entry.index + 1}`;
  return entry.role ? `${name} · ${ENTRY_ROLE_LABELS[entry.role]}` : name;
}

export function solutionInputName(key: string) {
  return /^solutions\.([^.]+)$/.exec(key)?.[1];
}

export function closureEntryMetric(
  ids: readonly string[],
  catalog: { metrics: readonly components['schemas']['SelectedMetric'][] }
) {
  return catalog.metrics.find((metric) => ids.includes(metric.id) && metric.species);
}

export function closureSpeciesName(
  code: string,
  catalog: { species: ReadonlyMap<string, Species | undefined> }
): string {
  return catalog.species.get(code)?.name ?? humanizeCode(code);
}
