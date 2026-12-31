import type { Principal } from '@/lib/api/endpoints/auth';
import {
  readSessionJson,
  readStored,
  removeSession,
  removeSignedInStorage,
  removeStored,
  signedInStorageKey,
  writeSessionJson,
  writeStored,
} from '@/lib/storage';

function workspaceStorageKey(principalId: string): string {
  return `fermplot.workspace.${principalId}`;
}

function tabWorkspaceKey(principalId: string): string {
  return signedInStorageKey(`${principalId}:workspace`, 'active');
}

const LAST_PRINCIPAL_STORAGE_KEY = 'fermplot.workspace.last-principal';

interface RememberedSession {
  principalId: string;
  workspaceId: string;
}

export function readRememberedSession(): RememberedSession | null {
  const principalId = readStored(LAST_PRINCIPAL_STORAGE_KEY);
  if (!principalId) return null;
  const tab = readSessionJson(tabWorkspaceKey(principalId));
  const workspaceId =
    typeof tab === 'string' && tab ? tab : readStored(workspaceStorageKey(principalId));
  return workspaceId ? { principalId, workspaceId } : null;
}

/** Called with each principal the server confirms; another sign-in's entries leave the tab. */
export function rememberPrincipal(principal: Principal): void {
  removeSignedInStorage(principal.id);
  if (!principal.active_workspace) return;
  writeSessionJson(tabWorkspaceKey(principal.id), principal.active_workspace.id);
  writeStored(workspaceStorageKey(principal.id), principal.active_workspace.id);
  writeStored(LAST_PRINCIPAL_STORAGE_KEY, principal.id);
}

export function forgetLastPrincipal(): void {
  removeStored(LAST_PRINCIPAL_STORAGE_KEY);
}

export function forgetRememberedWorkspace(principalId: string): void {
  removeSession(tabWorkspaceKey(principalId));
  removeStored(workspaceStorageKey(principalId));
  if (readStored(LAST_PRINCIPAL_STORAGE_KEY) === principalId) {
    removeStored(LAST_PRINCIPAL_STORAGE_KEY);
  }
}
