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

// What this tab's session storage refused to store or remove, for the rest of the page: an
// older stored value must never be read in place of it.
const refusedSession = new Map<string, string | null>();

/** The JSON this tab stored, or null when the key is unset or holds something unparseable. */
export function readSessionJson(key: string): unknown {
  return tolerating('readSessionJson', null, () => {
    const raw = refusedSession.has(key)
      ? refusedSession.get(key)
      : window.sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  });
}

function settleSession(operation: string, key: string, raw: string | null, change: () => void) {
  if (typeof window === 'undefined') return;
  const settled = tolerating(operation, false, () => {
    change();
    return true;
  });
  if (settled) refusedSession.delete(key);
  else refusedSession.set(key, raw);
}

/** Store JSON for this tab, or for the rest of the page when the tab's storage refuses it. */
export function writeSessionJson(key: string, value: unknown): void {
  const raw = JSON.stringify(value);
  settleSession('writeSessionJson', key, raw, () => {
    // A value the tab refuses, as when it is full, must not leave an older one for the next page.
    window.sessionStorage.removeItem(key);
    window.sessionStorage.setItem(key, raw);
  });
}

export function removeSession(key: string): void {
  settleSession('removeSession', key, null, () => window.sessionStorage.removeItem(key));
}

const SIGNED_IN_PREFIX = 'fermplot.signed-in.';

/**
 * Key for history that names runs or studies: one list per principal and workspace
 * (`scopeKey` from `useCurrentUser`), so another sign-in on the browser never reads it.
 */
export function signedInStorageKey(scopeKey: string, name: string): string {
  return `${SIGNED_IN_PREFIX}${scopeKey}.${name}`;
}

function removeSignedIn(storage: Storage, stale: (key: string) => boolean): void {
  const keys: string[] = [];
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (key && stale(key)) keys.push(key);
  }
  for (const key of keys) storage.removeItem(key);
}

/**
 * Remove the `signedInStorageKey` entries on this browser and tab: all of them when a session
 * ends, or all but `principalId`'s when that principal signs in. A `scopeKey` starts with the
 * principal's id and a colon.
 */
export function removeSignedInStorage(principalId?: string): void {
  const own = principalId === undefined ? null : `${SIGNED_IN_PREFIX}${principalId}:`;
  const stale = (key: string) =>
    key.startsWith(SIGNED_IN_PREFIX) && !(own !== null && key.startsWith(own));
  for (const key of [...refusedSession.keys()]) {
    if (stale(key)) refusedSession.delete(key);
  }
  tolerating<void>('removeSignedInStorage', undefined, () =>
    removeSignedIn(window.localStorage, stale)
  );
  tolerating<void>('removeSignedInStorage', undefined, () =>
    removeSignedIn(window.sessionStorage, stale)
  );
}
