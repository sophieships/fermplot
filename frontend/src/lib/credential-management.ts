// Mirrors `require_human_session` in `backend/app/api/endpoints/api_tokens.py`: minting,
// listing and revoking need at least the scientist role in the active workspace.
const MANAGEMENT_ROLES: ReadonlySet<string> = new Set(['scientist', 'admin']);

export function canManageAgentCredentials(role: string | undefined): boolean {
  return role !== undefined && MANAGEMENT_ROLES.has(role);
}
