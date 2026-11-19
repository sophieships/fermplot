import { readStored, removeSignedInStorage, removeStored, writeStored } from '@/lib/storage';
import type { Principal } from '@/lib/validation/auth.schema';

function workspaceStorageKey(principalId: string): string {
  return `fermplot.workspace.${principalId}`;
}

const LAST_PRINCIPAL_STORAGE_KEY = 'fermplot.workspace.last-principal';

interface RememberedSession {
  principalId: string;
  workspaceId: string;
}

export function readRememberedSession(): RememberedSession | null {
  const principalId = readStored(LAST_PRINCIPAL_STORAGE_KEY);
  if (!principalId) return null;
  const workspaceId = readStored(workspaceStorageKey(principalId));
  return workspaceId ? { principalId, workspaceId } : null;
}

/** Called with each principal the server confirms; another sign-in's entries leave the tab. */
export function rememberPrincipal(principal: Principal): void {
  removeSignedInStorage(principal.id);
  if (!principal.active_workspace) return;
  writeStored(workspaceStorageKey(principal.id), principal.active_workspace.id);
  writeStored(LAST_PRINCIPAL_STORAGE_KEY, principal.id);
}

export function forgetLastPrincipal(): void {
  removeStored(LAST_PRINCIPAL_STORAGE_KEY);
}

export function forgetRememberedWorkspace(principalId: string): void {
  removeStored(workspaceStorageKey(principalId));
  if (readStored(LAST_PRINCIPAL_STORAGE_KEY) === principalId) {
    removeStored(LAST_PRINCIPAL_STORAGE_KEY);
  }
}
