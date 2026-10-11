import type { Experiment } from '@/lib/validation/experiments.schema';
import type { TransitionAction } from '@/lib/validation/experiment-actions.schema';
import type { PlanningOperation } from '@/lib/validation/capabilities.schema';

export const transitionLabels: Record<TransitionAction, string> = {
  start: 'Start experiment',
  complete: 'Complete experiment',
  reopen: 'Reopen experiment',
  archive: 'Archive experiment',
  restore: 'Restore experiment',
  classify_legacy: 'Classify legacy experiment',
};
export const transitionOperations: Record<TransitionAction, PlanningOperation> = {
  start: 'experiments.start',
  complete: 'experiments.complete',
  reopen: 'experiments.reopen',
  archive: 'experiments.archive',
  restore: 'experiments.restore',
  classify_legacy: 'experiments.classify_legacy',
};
export function transitionAvailable(experiment: Experiment, action: TransitionAction): boolean {
  switch (action) {
    case 'start':
      return experiment.status === 'planned';
    case 'complete':
      return experiment.status === 'active' && experiment.run_count > 0;
    case 'reopen':
      return experiment.status === 'completed';
    case 'archive':
      return ['planned', 'active', 'completed'].includes(experiment.status);
    case 'restore':
      return experiment.status === 'archived';
    case 'classify_legacy':
      return experiment.status === 'legacy';
  }
}
