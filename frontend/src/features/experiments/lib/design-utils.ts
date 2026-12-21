import type {
  DesignCatalogUnit,
  Factor,
  FactorVersion,
  PlannedUnit,
} from '@/lib/api/endpoints/experiment-design';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { humanizeCode } from '@/lib/status';
import { FactorKindSchema, SampleRoleSchema } from '@/lib/validation/experiment-design.schema';
import { isExperimentEditable, isKnownExperimentStatus } from '@/lib/validation/experiments.schema';

export const DESIGN_PAGE_SIZE = 20;
export const FACTOR_CAPACITY = 20;
export const UNIT_CAPACITY = 500;
export const REFERENCE_CAPACITY = 12;
export const designSelectClass =
  'border-input bg-background focus-visible:ring-ring h-9 w-full rounded-md border px-2 text-sm focus-visible:ring-2 disabled:opacity-60';
export const confirmationBindingRefusals = {
  confirmation_already_bound:
    'This confirmation unit cannot accept another run. Choose a different unit.',
  confirmation_response_changed:
    'The response changed or was retired. Review a new prediction before assigning a run.',
  confirmation_requires_fresh_run:
    'A prediction check requires an unused draft run created after the prediction was saved, with no observations or results.',
};
export const confirmationStatus = {
  awaiting_run: 'Prediction check awaiting a run',
  bound: 'Prediction check assigned',
  closed: 'Prediction check closed',
};
export const designFieldLabels: Record<string, string> = {
  name: 'Name',
  kind: 'Type',
  position: 'Order',
  unit_id: 'Unit',
  dimensionless: 'Unit choice',
  levels: 'Levels',
  label: 'Label',
  sample_role: 'Sample role',
  design_role: 'Design role',
  replicate_kind: 'Replicate kind',
  block_label: 'Block',
  whole_plot_label: 'Whole-plot label',
  replicate_group: 'Replicate group',
  placement: 'Placement',
  note: 'Note',
  value_numeric: 'Numeric value',
  value_categorical: 'Level',
  provenance: 'Provenance',
  reason: 'Reason',
};
export function plannedUnitLabel(unit: Pick<PlannedUnit, 'label' | 'position'>): string {
  return unit.label || `Unit at position ${unit.position}`;
}
/** True for a sample role this client can name, including the inherited `unclassified`. */
export function hasKnownSampleRole(unit: Pick<PlannedUnit, 'sample_role'>): boolean {
  return (
    unit.sample_role === 'unclassified' || SampleRoleSchema.safeParse(unit.sample_role).success
  );
}
export function hasKnownFactorKind(factor: Factor): boolean {
  return (
    FactorKindSchema.safeParse(factor.kind).success &&
    FactorKindSchema.safeParse(factor.active_version.kind).success
  );
}
export function factorUnitLabel(
  version: FactorVersion,
  units: readonly DesignCatalogUnit[]
): string {
  if (version.kind === 'categorical') return 'Declared levels';
  if (version.kind !== 'numeric') return 'Unknown factor type';
  if (version.dimensionless) return 'Dimensionless';
  const unit = units.find((item) => item.id === version.unit_id);
  return unit ? unit.symbol : 'Unit unavailable';
}
export function designReadOnlyReason(
  experiment: Pick<Experiment, 'status' | 'editable'>,
  role?: string
): string | null {
  if (!isKnownExperimentStatus(experiment.status))
    return 'Unknown experiment status. This experiment is read-only.';
  if (!isExperimentEditable(experiment))
    return `${humanizeCode(experiment.status)} experiment designs are read-only.`;
  return role === 'scientist' || role === 'admin'
    ? null
    : 'Only workspace scientists and administrators can edit the experiment design.';
}
export function nonblank(value: string): string | null {
  return value.trim() || null;
}
