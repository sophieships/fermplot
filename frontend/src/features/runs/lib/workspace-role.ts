/** Mirrors `WORKSPACE_ROLE_LEVEL` (`backend/app/core/authorization.py:19-24`). */
export const WORKSPACE_ROLE_LEVEL = {
  viewer: 0,
  technician: 1,
  scientist: 2,
  admin: 3,
} as const;

export type WorkspaceRole = keyof typeof WORKSPACE_ROLE_LEVEL;

export function roleLevel(role: string | undefined): number | undefined {
  if (role === undefined) return undefined;
  return (WORKSPACE_ROLE_LEVEL as Record<string, number | undefined>)[role];
}

// Advisory only: the server decides and a 403 still reaches a toast. An unresolved role
// must permit (auth still loading). An unknown role is mirror drift; the backend is
// fail-closed on it (`WORKSPACE_ROLE_LEVEL.get(role, -1)`), so permitting lets it deliver the 403.
export function permitsWorkspaceWrite(role: string | undefined, required: WorkspaceRole): boolean {
  const level = roleLevel(role);
  return level === undefined || level >= WORKSPACE_ROLE_LEVEL[required];
}
