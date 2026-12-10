import { linkOptions } from '@tanstack/react-router';
import type { Experiment } from '@/lib/api/endpoints/experiments';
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

export function compareLink(runIds: readonly string[]) {
  return linkOptions({ to: '/analytics/compare', search: { runs: runIds.join(',') } });
}
