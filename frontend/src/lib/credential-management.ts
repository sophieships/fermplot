const MANAGEMENT_ROLES: ReadonlySet<string> = new Set(['scientist', 'admin']);

export function canManageAgentCredentials(role: string | undefined): boolean {
  return role !== undefined && MANAGEMENT_ROLES.has(role);
}
