/**
 * The workspace-role ladder, and the one rule for reading it on the client.
 *
 * Lives here rather than inside a hook because two run surfaces gate on it — the analysis
 * writes and the run-detail actions — and a second copy of the ladder is how it drifts from
 * `WORKSPACE_ROLE_LEVEL` in `backend/app/core/authorization.py:19-24`.
 */

/** Mirrors `WORKSPACE_ROLE_LEVEL` (`backend/app/core/authorization.py:19-24`). */
export const WORKSPACE_ROLE_LEVEL = {
  viewer: 0,
  technician: 1,
  scientist: 2,
  admin: 3,
} as const;

export type WorkspaceRole = keyof typeof WORKSPACE_ROLE_LEVEL;

/** The ladder position of a workspace role, or undefined for one this map has not heard of. */
export function roleLevel(role: string | undefined): number | undefined {
  if (role === undefined) return undefined;
  return (WORKSPACE_ROLE_LEVEL as Record<string, number | undefined>)[role];
}

/**
 * Whether the server is actually enforcing workspace roles.
 *
 * `require_workspace_role` returns the principal unchecked while enforcement is dormant
 * (`backend/app/core/authorization.py:68-69`), but `/auth/me` resolves workspace context either
 * way (`get_principal_context`, `backend/app/core/auth.py:478-484`), so a role arrives even when
 * it means nothing. Gating on the role alone would disable the writes — and explain the block
 * with a rule the server is not applying — for a technician the API would accept.
 */
export function workspaceEnforcementEnabled(): boolean {
  return process.env.NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED === 'true';
}

/**
 * Whether the client should let a write at `required` be attempted.
 *
 * Advisory, never a control: the server decides, and a 403 still has to reach a toast. An
 * unresolved role — auth still loading, an unregistered principal, or a workspace selection
 * still pending across several memberships — and a role this map has not heard of both permit
 * the attempt, so drift from `authorization.py:19-24` cannot lock out a principal the backend
 * allows.
 */
export function permitsWorkspaceWrite(role: string | undefined, required: WorkspaceRole): boolean {
  if (!workspaceEnforcementEnabled()) return true;
  const level = roleLevel(role);
  return level === undefined || level >= WORKSPACE_ROLE_LEVEL[required];
}
