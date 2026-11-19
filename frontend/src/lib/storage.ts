import { logError } from '@/lib/error-utils';

// Every Web Storage accessor throws where storage is unavailable — private mode, blocked
// site data — and a stored value can be anything a past version wrote. This is the one place
// that recovers from either, so no feature has to; nothing else in the app touches
// `localStorage` or `sessionStorage`.
function tolerating<T>(operation: string, fallback: T, read: () => T): T {
  if (typeof window === 'undefined') return fallback;
  try {
    return read();
  } catch (error) {
    logError(error, { operation });
    return fallback;
  }
}

export function readStored(key: string): string | null {
  return tolerating('readStored', null, () => window.localStorage.getItem(key) ?? null);
}

export function writeStored(key: string, value: string): void {
  tolerating<void>('writeStored', undefined, () => window.localStorage.setItem(key, value));
}

export function removeStored(key: string): void {
  tolerating<void>('removeStored', undefined, () => window.localStorage.removeItem(key));
}

/** The stored JSON, or null when the key is unset or holds something unparseable. */
export function readStoredJson(key: string): unknown {
  return tolerating('readStoredJson', null, () => {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  });
}

export function writeStoredJson(key: string, value: unknown): void {
  writeStored(key, JSON.stringify(value));
}

/** The JSON this tab stored, or null when the key is unset or holds something unparseable. */
export function readSessionJson(key: string): unknown {
  return tolerating('readSessionJson', null, () => {
    const raw = window.sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  });
}

/** Store JSON for this tab; a value that cannot be stored removes the one it would replace. */
export function writeSessionJson(key: string, value: unknown): void {
  const stored = tolerating('writeSessionJson', false, () => {
    window.sessionStorage.setItem(key, JSON.stringify(value));
    return true;
  });
  if (!stored) removeSession(key);
}

export function removeSession(key: string): void {
  tolerating<void>('removeSession', undefined, () => window.sessionStorage.removeItem(key));
}

const SIGNED_IN_PREFIX = 'fermplot.signed-in.';

/**
 * Key for history that names runs or studies: one list per principal and workspace
 * (`scopeKey` from `useCurrentUser`), so another sign-in on the browser never reads it.
 */
export function signedInStorageKey(scopeKey: string, name: string): string {
  return `${SIGNED_IN_PREFIX}${scopeKey}.${name}`;
}

function removeSignedIn(storage: Storage): void {
  const keys: string[] = [];
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (key?.startsWith(SIGNED_IN_PREFIX)) keys.push(key);
  }
  for (const key of keys) storage.removeItem(key);
}

/** Remove every `signedInStorageKey` entry on this browser and tab; called on sign-out. */
export function removeSignedInStorage(): void {
  tolerating<void>('removeSignedInStorage', undefined, () => removeSignedIn(window.localStorage));
  tolerating<void>('removeSignedInStorage', undefined, () =>
    removeSignedIn(window.sessionStorage)
  );
}
