import type {
  DelegatedResourceMode,
  DelegatedScope,
} from '@/lib/validation/delegated-credentials.schema';

export const SCOPE_LABELS: Record<DelegatedScope, string> = {
  'files:stage': 'Folder upload only',
  'data:read': 'Read runs and measurements',
  'experiments:read': 'Read experiments',
  'experiments:draft': 'Draft planned experiments',
  'artifacts:read': 'Read artifacts and boards',
  'artifacts:draft': 'Draft artifacts and boards',
  'templates:read': 'Read templates',
  'export:read': 'Export scientific bundles',
};

export const RESOURCE_MODE_LABELS: Record<DelegatedResourceMode, string> = {
  workspace: 'Whole workspace',
  runs: 'Fixed runs',
};
