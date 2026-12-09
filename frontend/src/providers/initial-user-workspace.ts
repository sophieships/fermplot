import type { Principal, WorkspaceAccess } from '@/lib/api/endpoints/auth';

export function initialUserWorkspace(principal: Principal): WorkspaceAccess | undefined {
  if (principal.active_workspace) return;
  if (principal.demo) {
    return principal.workspaces.find(
      (workspace) => workspace.id === principal.example_workspace_id
    );
  }
  if (principal.workspaces.length !== 2) return;

  const ownWorkspaces = principal.workspaces.filter(
    (workspace) => workspace.id !== principal.example_workspace_id
  );
  const [workspace] = ownWorkspaces;
  return ownWorkspaces.length === 1 && workspace?.role === 'admin' ? workspace : undefined;
}
