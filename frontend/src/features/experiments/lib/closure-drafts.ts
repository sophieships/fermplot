import type { EntryRoleOption, ScientificSpecV2Output } from '@/lib/api/endpoints/balance-methods';
import type { Species } from '@/lib/api/endpoints/species';
import type { components } from '@/lib/api/generated/openapi';
import { ENTRY_ROLE_LABELS, type EntryRole } from '@/lib/balance-role-labels';
import { humanizeCode } from '@/lib/status';
import {
  buildResponseInput,
  type ResponseInputDraft,
  responseInputDraft,
} from './response-spec-drafts';

type Schemas = components['schemas'];
type SpeciesEntry = Schemas['SpeciesEntry-Output'];
type ClosureCalculation = Schemas['ClosureCalculation'];
type Gas = NonNullable<ScientificSpecV2Output['absent_gases']>[number];
type EntrySort = NonNullable<SpeciesEntry['sort']>;
type Element = ClosureCalculation['parameters']['element'];

export const CLOSURE_ELEMENTS: readonly Element[] = ['carbon', 'nitrogen', 'electrons'];
export const ENTRY_SORTS: readonly EntrySort[] = ['flow_only', 'unassayed'];
export const CLOSURE_GASES: readonly Gas[] = ['oxygen', 'carbon_dioxide'];

export type ClosureEntryDraft = {
  id: string;
  inputs: Partial<Record<EntryRole, ResponseInputDraft>>;
  sort: EntrySort | null;
};

export type ClosureDraft = {
  element: Element | null;
  entries: ClosureEntryDraft[];
  absentGases: Gas[];
  gas: ScientificSpecV2Output['gas'];
};

export type ClosureCatalog = {
  metrics: readonly Schemas['SelectedMetric'][];
  species: ReadonlyMap<string, Species | undefined>;
  entryRoles: readonly EntryRoleOption[];
};

export function newClosureEntry(): ClosureEntryDraft {
  return { id: crypto.randomUUID(), inputs: {}, sort: null };
}

export function closureDraft(spec?: ScientificSpecV2Output): ClosureDraft {
  return {
    element: spec?.calculation.method === 'closure:v1' ? spec.calculation.parameters.element : null,
    entries: spec?.species?.map(({ inputs, sort }, index) => ({
      id: String(index),
      inputs: Object.fromEntries(
        Object.entries(inputs).map(([role, input]) => [role, responseInputDraft(input)])
      ),
      sort: sort ?? null,
    })) ?? [newClosureEntry()],
    absentGases: spec?.absent_gases ?? [],
    gas: spec?.gas,
  };
}

export function closureEntryMetricIds(entry: ClosureEntryDraft): string[] {
  return Object.values(entry.inputs)
    .map((input) => input.metricId)
    .filter(Boolean);
}

export function closureEntryMeasured(entry: ClosureEntryDraft): boolean {
  return Boolean(entry.inputs.concentration?.metricId || entry.inputs.optical_density?.metricId);
}

export function closureEntryMetric(ids: readonly string[], catalog: ClosureCatalog) {
  return catalog.metrics.find((metric) => ids.includes(metric.id) && metric.species);
}

export function closureSpeciesName(code: string, catalog: ClosureCatalog): string {
  return catalog.species.get(code)?.name ?? humanizeCode(code);
}

function checkEntrySpecies(
  entry: ClosureEntryDraft,
  draft: ClosureDraft,
  catalog: ClosureCatalog,
  listed: Set<string>,
  errors: string[]
) {
  const metrics = closureEntryMetricIds(entry).map((id) =>
    catalog.metrics.find((metric) => metric.id === id)
  );
  const code = metrics[0]?.species;
  if (metrics.some((metric) => !metric) || (code && !catalog.species.has(code))) {
    errors.push('Wait for the metric and species information to load.');
    return;
  }
  if (!code || metrics.some((metric) => metric?.species !== code)) {
    errors.push('Choose metrics that name one species.');
    return;
  }
  const name = closureSpeciesName(code, catalog);
  if (!catalog.species.get(code)?.formula) errors.push(`${name} needs a formula.`);
  if (listed.has(code)) errors.push(`${name} is listed more than once.`);
  listed.add(code);
  if (draft.absentGases.some((gas) => gas === code)) errors.push(`${name} is declared absent.`);
  if (draft.gas && CLOSURE_GASES.some((gas) => gas === code))
    errors.push(`${name} is provided by the saved gas form.`);
  if (code === 'carbon_dioxide') {
    if (entry.inputs.delivered?.metricId) errors.push('Carbon dioxide has no delivered input.');
    if (!closureEntryMeasured(entry) && entry.sort === 'unassayed')
      errors.push('An unmeasured carbon dioxide entry requires Flow only.');
  }
}

export function buildClosureSpec(
  draft: ClosureDraft,
  gap: number,
  errors: string[],
  catalog?: ClosureCatalog
) {
  if (!draft.element) errors.push('Choose an element.');
  if (!draft.entries.length) errors.push('Add at least one species entry.');
  const listed = new Set<string>();
  const species = draft.entries.map((entry, index): SpeciesEntry => {
    const entryErrors: string[] = [];
    const inputs: SpeciesEntry['inputs'] = {};
    for (const [role, input] of Object.entries(entry.inputs)) {
      if (!input.metricId) continue;
      const inputErrors: string[] = [];
      inputs[role as EntryRole] = buildResponseInput(input, inputErrors);
      entryErrors.push(
        ...inputErrors.map((message) => `${ENTRY_ROLE_LABELS[role as EntryRole]}: ${message}`)
      );
    }
    const sort = closureEntryMeasured(entry) ? null : entry.sort;
    if (!Object.keys(inputs).length) entryErrors.push('Choose at least one metric.');
    else if (catalog) checkEntrySpecies(entry, draft, catalog, listed, entryErrors);
    if (!closureEntryMeasured(entry) && !sort) entryErrors.push('Choose an entry sort.');
    errors.push(...entryErrors.map((message) => `Entry ${index + 1}: ${message}`));
    return { inputs, ...(sort ? { sort } : {}) };
  });
  if (!draft.element || errors.length) return;
  return {
    calculation: {
      method: 'closure:v1',
      parameters: { element: draft.element, max_bracket_gap_hours: gap },
    } satisfies ClosureCalculation,
    species,
    ...(draft.absentGases.length ? { absent_gases: draft.absentGases } : {}),
    ...(draft.gas ? { gas: draft.gas } : {}),
  };
}
