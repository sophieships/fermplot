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
  nodeEnv: string | undefined;
  authMode: string | undefined;
  workspaceEnforcementEnabled: string | undefined;
}

export function isDevPersonaSelectionEnabled({
  nodeEnv,
  authMode,
  workspaceEnforcementEnabled,
}: DevAuthEnvironment): boolean {
  return (
    nodeEnv === 'development' && authMode === 'disabled' && workspaceEnforcementEnabled === 'true'
  );
}

export const devPersonaSelectionEnabled = isDevPersonaSelectionEnabled({
  nodeEnv: process.env.NODE_ENV,
  authMode: process.env.NEXT_PUBLIC_AUTH_MODE,
  workspaceEnforcementEnabled: process.env.NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED,
});

export function devPersonaKeyForPrincipal(principalId: string): DevPersonaKey | null {
  return devPersonas.find((persona) => persona.principalId === principalId)?.key ?? null;
}

export function setDevPersonaCookie(personaKey: DevPersonaKey): void {
  // biome-ignore lint/suspicious/noDocumentCookie: this dev-only session selector must be sent with same-origin API requests.
  document.cookie = `${DEV_PERSONA_COOKIE}=${personaKey}; Path=/; SameSite=Lax`;
}
