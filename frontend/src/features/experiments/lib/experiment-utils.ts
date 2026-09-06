import { experimentIdLabel } from '@/features/runs/lib/run-utils';
import { isAPIError } from '@/lib/api/errors';
import type { Experiment } from '@/lib/validation/experiments.schema';

/** The name, or a prefix of the id when the stored name is blank. */
export function experimentDisplayName(experiment: Pick<Experiment, 'id' | 'name'>): string {
  return experiment.name.trim() || experimentIdLabel(experiment.id);
}

export function runCountLabel(count: number): string {
  return `${count.toLocaleString('en-GB')} ${count === 1 ? 'run' : 'runs'}`;
}

export function experimentRunsHref(experimentId: string): string {
  return `/runs?experiment_id=${encodeURIComponent(experimentId)}`;
}

/** The upload page with this planned unit preselected; the context is still reviewed there. */
export function uploadDestinationHref(experimentId: string, unitId: string): string {
  const params = new URLSearchParams({ experiment_id: experimentId, unit_id: unitId });
  return `/upload?${params.toString()}`;
}

export function compareHref(runIds: readonly string[]): string {
  const params = new URLSearchParams();
  params.set('runs', runIds.join(','));
  return `/analytics/compare?${params.toString()}`;
}

export function isExperimentAccessError(error: unknown): boolean {
  return isAPIError(error) && [401, 403, 404].includes(error.status);
}
