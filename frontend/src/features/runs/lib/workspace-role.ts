/** Mirrors the ladder in `backend/app/kernel/roles.py`. */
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
// fail-closed on it (`role_at_least`), so permitting lets it deliver the 403.
export function permitsWorkspaceWrite(role: string | undefined, required: WorkspaceRole): boolean {
  const level = roleLevel(role);
  return level === undefined || level >= WORKSPACE_ROLE_LEVEL[required];
}
