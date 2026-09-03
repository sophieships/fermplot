import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';

/**
 * Mirrors `DEMO_WORKSPACE_SLUG` (`backend/app/db/ensure_demo_workspace.py`); the id differs
 * per deployment, and nothing in the principal payload flags the demo workspace.
 */
export const DEMO_WORKSPACE_SLUG = 'demo-lab';

/** Null when the principal holds no membership in the demo workspace, and when it is already active. */
export function switchableDemoWorkspace(principal: Principal | null): WorkspaceAccess | null {
  if (!principal) return null;
  const activeId = principal.active_workspace?.id;
  return (
    principal.workspaces.find(
      (workspace) => workspace.slug === DEMO_WORKSPACE_SLUG && workspace.id !== activeId
    ) ?? null
  );
}
