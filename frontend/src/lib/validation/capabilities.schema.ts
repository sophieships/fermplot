export type SwitchableCapability = 'artifacts' | 'reports' | 'agent_access';
export type CapabilityName = 'planning' | 'responses' | SwitchableCapability;

type ResponseOperation =
  | 'responses.read'
  | 'responses.write'
  | 'responses.recompute'
  | 'response_jobs.read'
  | 'response_jobs.cancel';
type ArtifactOperation =
  | 'artifacts.read'
  | 'artifacts.preview'
  | 'artifacts.create'
  | 'artifacts.version'
  | 'artifacts.refresh'
  | 'artifacts.archive'
  | 'artifacts.cancel_materialization'
  | 'boards.read'
  | 'boards.create'
  | 'boards.update'
  | 'boards.archive'
  | 'templates.read'
  | 'templates.preview'
  | 'templates.instantiate';
export type SessionOperation =
  | 'reports.read'
  | 'reports.publish'
  | PlanningOperation
  | ResponseOperation
  | ArtifactOperation;
export type PlanningOperation =
  | 'experiments.read'
  | 'experiments.upload_destination'
  | 'experiments.export'
  | 'experiments.create'
  | 'experiments.duplicate'
  | 'experiments.update'
  | 'experiments.design.write'
  | 'experiments.bind'
  | 'experiments.unassign'
  | 'experiments.move'
  | 'experiments.reference.write'
  | 'experiments.start'
  | 'experiments.complete'
  | 'experiments.reopen'
  | 'experiments.archive'
  | 'experiments.restore'
  | 'experiments.classify_legacy';
