import type { CapabilityName, SessionCapabilities } from '@/lib/validation/capabilities.schema';

type Role = 'viewer' | 'technician' | 'scientist' | 'admin';

const LEVEL: Record<Role, number> = { viewer: 0, technician: 1, scientist: 2, admin: 3 };

// The floors of `PLANNING_OPERATIONS`, `RESPONSE_OPERATIONS` and `ARTIFACT_OPERATIONS`
// in `backend/app/core/capabilities.py`, so a fixture is what `session_capabilities`
// answers for that role.
const PLANNING: Record<string, Role> = {
  'experiments.upload_destination': 'technician',
  'experiments.create': 'scientist',
  'experiments.duplicate': 'scientist',
  'experiments.update': 'scientist',
  'experiments.design.write': 'scientist',
  'experiments.bind': 'scientist',
  'experiments.unassign': 'scientist',
  'experiments.move': 'scientist',
  'experiments.reference.write': 'scientist',
  'experiments.start': 'scientist',
  'experiments.complete': 'scientist',
  'experiments.reopen': 'scientist',
  'experiments.archive': 'admin',
  'experiments.restore': 'admin',
  'experiments.classify_legacy': 'admin',
};
const RESPONSES: Record<string, Role> = {
  'responses.write': 'scientist',
  'responses.recompute': 'scientist',
  'response_jobs.cancel': 'scientist',
};
const ARTIFACTS: Record<string, Role> = {
  'artifacts.create': 'technician',
  'artifacts.version': 'technician',
  'artifacts.refresh': 'technician',
  'artifacts.archive': 'technician',
  'artifacts.cancel_materialization': 'technician',
  'boards.create': 'technician',
  'boards.update': 'technician',
  'boards.archive': 'technician',
  'templates.instantiate': 'technician',
};

function reaching(floors: Record<string, Role>, role: Role): string[] {
  return Object.entries(floors)
    .filter(([, floor]) => LEVEL[role] >= LEVEL[floor])
    .map(([operation]) => operation);
}

/**
 * `GET /api/capabilities` as `session_capabilities` projects it for one workspace role,
 * with the named capabilities enabled and the rest off.
 */
export function sessionCapabilities({
  workspaceId,
  role,
  enabled = [],
}: {
  workspaceId: string;
  role: Role;
  enabled?: readonly CapabilityName[];
}): SessionCapabilities {
  const on = (name: CapabilityName) => enabled.includes(name);
  return {
    schema_version: 1,
    schema_digest: 'a'.repeat(64),
    workspace_id: workspaceId,
    context_required: false,
    limits: {},
    delegated: null,
    capabilities: {
      planning: {
        enabled: on('planning'),
        operations: [
          'experiments.read',
          'experiments.export',
          ...(on('planning') ? reaching(PLANNING, role) : []),
        ].sort(),
      },
      responses: {
        enabled: on('responses'),
        operations: on('responses')
          ? ['responses.read', 'response_jobs.read', ...reaching(RESPONSES, role)].sort()
          : [],
      },
      artifacts: {
        enabled: on('artifacts'),
        operations: [
          'artifacts.read',
          'artifacts.preview',
          'boards.read',
          'templates.read',
          'templates.preview',
          ...(on('artifacts') ? reaching(ARTIFACTS, role) : []),
        ].sort(),
      },
      reports: {
        enabled: on('reports'),
        operations: ['reports.read', ...(on('reports') && LEVEL[role] >= LEVEL.scientist ? ['reports.publish'] : [])].sort(),
      },
      agent_access: { enabled: on('agent_access'), operations: [] },
      screening: { enabled: on('screening'), operations: [] },
    },
  };
}
