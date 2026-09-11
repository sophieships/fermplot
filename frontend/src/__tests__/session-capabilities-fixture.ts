import { readFileSync } from 'node:fs';
import path from 'node:path';
import {
  SessionCapabilitiesSchema,
  type SessionCapabilities,
} from '@/lib/validation/capabilities.schema';

const contract = SessionCapabilitiesSchema.parse(
  JSON.parse(
    readFileSync(
      path.resolve(__dirname, '../../../docs/contracts/fixtures/capabilities-v1.json'),
      'utf8'
    )
  )
);

/** The backend's disabled projection with explicitly advertised test capabilities. */
export function sessionCapabilities({
  workspaceId,
  capabilities = {},
}: {
  workspaceId: string;
  capabilities?: Partial<SessionCapabilities['capabilities']>;
}): SessionCapabilities {
  return SessionCapabilitiesSchema.parse({
    ...contract,
    workspace_id: workspaceId,
    capabilities: { ...contract.capabilities, ...capabilities },
  });
}
