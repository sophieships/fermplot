import { type AuthMode, authMode } from '@/lib/auth-mode';

export const DEV_PERSONA_COOKIE = 'fermplot_dev_persona';

export const devPersonas = [
  {
    key: 'developer',
    principalId: '00000000-0000-0000-0000-000000000200',
    label: 'Developer',
  },
  {
    key: 'company-scientist',
    principalId: '00000000-0000-0000-0000-000000000201',
    label: 'Company Scientist',
  },
  {
    key: 'workspace-administrator',
    principalId: '00000000-0000-0000-0000-000000000202',
    label: 'Workspace Administrator',
  },
] as const;

export type DevPersonaKey = (typeof devPersonas)[number]['key'];

interface DevAuthEnvironment {
  buildMode: string;
  authMode: AuthMode;
}

export function isDevPersonaSelectionEnabled({ buildMode, authMode }: DevAuthEnvironment): boolean {
  return buildMode === 'development' && authMode === 'disabled';
}

export function devPersonaSelectionEnabled(): boolean {
  return isDevPersonaSelectionEnabled({ buildMode: import.meta.env.MODE, authMode: authMode() });
}

export function devPersonaKeyForPrincipal(principalId: string): DevPersonaKey | null {
  return devPersonas.find((persona) => persona.principalId === principalId)?.key ?? null;
}

export function setDevPersonaCookie(personaKey: DevPersonaKey): void {
  // This dev-only session selector must be sent with same-origin API requests.
  document.cookie = `${DEV_PERSONA_COOKIE}=${personaKey}; Path=/; SameSite=Lax`;
}
