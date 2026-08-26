import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';

/**
 * The slug of the seeded demo workspace, mirroring `DEMO_WORKSPACE_SLUG`
 * (`backend/app/db/ensure_demo_workspace.py`).
 *
 * A slug rather than an id because the id differs per deployment while the slug is what
 * `ensure_demo_workspace` creates and what `approve_access_request` looks the workspace up
 * by when it admits someone to it. Nothing in the principal payload flags a workspace as
 * the demo one, so the slug is the only thing the client can match on.
 */
export const DEMO_WORKSPACE_SLUG = 'demo-lab';

/**
 * The demo workspace this principal could switch into, if there is one.
 *
 * Null when they hold no membership in it — approval grants it only when the reviewer
 * ticked "also admit to the demo workspace" — and null when it is already the active
 * workspace, because an offer to go where you already are is not an offer. Callers use
 * that null to *omit* the control: an action that lands on the same empty list the reader
 * is already looking at is worse than no action.
 */
export function switchableDemoWorkspace(principal: Principal | null): WorkspaceAccess | null {
  if (!principal) return null;
  const activeId = principal.active_workspace?.id;
  return (
    principal.workspaces.find(
      (workspace) => workspace.slug === DEMO_WORKSPACE_SLUG && workspace.id !== activeId
    ) ?? null
  );
}
