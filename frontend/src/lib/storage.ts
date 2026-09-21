import { logError } from '@/lib/error-utils';

// Every `localStorage` accessor throws where storage is unavailable — private mode, blocked
// site data — and a stored value can be anything a past version wrote. This is the one place
// that recovers from either, so no feature has to; nothing else in the app touches
// `localStorage`.
function tolerating<T>(operation: string, fallback: T, read: () => T): T {
  if (typeof window === 'undefined') return fallback;
  try {
    return read();
    // eslint-disable-next-line fermplot/no-swallowed-errors -- the single boundary the rule keeps singular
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
