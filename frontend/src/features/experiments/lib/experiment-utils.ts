import { linkOptions } from '@tanstack/react-router';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import type { components } from '@/lib/api/generated/openapi';
import { experimentIdLabel } from '@/lib/run-utils';

/** The name, or a prefix of the id when the stored name is blank. */
export function experimentDisplayName(experiment: Pick<Experiment, 'id' | 'name'>): string {
  return experiment.name.trim() || experimentIdLabel(experiment.id);
}

export function experimentRunsLink(experimentId: string) {
  return linkOptions({ to: '/runs', search: { experiment_id: experimentId } });
}

export function uploadDestinationLink(experimentId: string, unitId: string) {
  return linkOptions({ to: '/upload', search: { experiment_id: experimentId, unit_id: unitId } });
}

export function compareLink(runIds: readonly string[], group?: 'treatment') {
  return linkOptions({ to: '/analytics/compare', search: { runs: runIds.join(','), group } });
}

export function homeTreatmentSelection(
  treatments: readonly components['schemas']['TreatmentRead'][]
) {
  const home = treatments.filter(
    ({ kind, run_ids }) => kind !== 'reference_run' && run_ids.length > 0
  );
  return {
    runIds: [...new Set(home.flatMap(({ run_ids }) => run_ids))],
    treatmentCount: home.length,
  };
}
