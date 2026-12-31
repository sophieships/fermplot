import type { SessionCapabilities } from '@/lib/api/endpoints/capabilities';
import projection from '../../../docs/contracts/fixtures/capabilities-v1.json';

const { schema_version, ...fields } = projection;
if (schema_version !== 1) throw new Error('Expected a v1 capability fixture');
const contract = { ...fields, schema_version } satisfies SessionCapabilities;

export function sessionCapabilities({
  workspaceId,
  capabilities = {},
}: {
  workspaceId: string;
  capabilities?: Partial<SessionCapabilities['capabilities']>;
}): SessionCapabilities {
  return {
    ...contract,
    workspace_id: workspaceId,
    capabilities: { ...contract.capabilities, ...capabilities },
  };
}

export const writableArtifacts = {
  enabled: true,
  operations: [...contract.capabilities.artifacts.operations, 'artifacts.create'],
};
