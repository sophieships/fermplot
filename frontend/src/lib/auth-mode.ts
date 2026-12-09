import type { components } from '@/lib/api/generated/openapi';

export type AuthMode = components['schemas']['AuthMode'];

let loaded: AuthMode | null = null;
let privacyUrl: string | null = null;

export function setAuthMode(mode: AuthMode): void {
  loaded = mode;
}

/** The deployment's mode, which `main.tsx` loads before the app renders. */
export function authMode(): AuthMode {
  if (loaded === null) throw new Error('The auth mode was read before it loaded');
  return loaded;
}

export function setPrivacyNoticeUrl(url: string | null): void {
  privacyUrl = url;
}

export function privacyNoticeUrl(): string | null {
  return privacyUrl;
}
