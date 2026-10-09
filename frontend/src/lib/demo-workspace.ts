import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';

/** Null when the principal holds no membership in the example workspace, and when it is already active. */
export function switchableDemoWorkspace(principal: Principal | null): WorkspaceAccess | null {
  const exampleId = principal?.example_workspace_id;
  if (!principal || !exampleId || exampleId === principal.active_workspace?.id) return null;
  return principal.workspaces.find((workspace) => workspace.id === exampleId) ?? null;
}
