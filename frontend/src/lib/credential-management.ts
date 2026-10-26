// Mirrors `require_minting_access` in `backend/app/api/endpoints/api_tokens.py`: minting
// needs at least the scientist role in the active workspace.
const MANAGEMENT_ROLES: ReadonlySet<string> = new Set(['scientist', 'admin']);

export function canManageAgentCredentials(role: string | undefined): boolean {
  return role !== undefined && MANAGEMENT_ROLES.has(role);
}
