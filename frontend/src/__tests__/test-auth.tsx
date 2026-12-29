import { type ReactNode, useContext } from 'react';
import type { Principal, WorkspaceAccess } from '@/lib/api/endpoints/auth';
import { AuthContext, type CurrentUser } from '@/providers/auth-provider';

export interface TestUser extends Partial<Omit<CurrentUser, 'principal'>> {
  /** The user's role in the active workspace. Setting it, or `workspaceId`, opens a workspace. */
  role?: WorkspaceAccess['role'];
  workspaceId?: string;
  workspaceName?: string;
  principal?: Partial<Principal> | null;
}

/** A function is read again on each render of the provider, so `rerender` picks up a changed role. */
export type TestAuth = TestUser | (() => TestUser);

async function notStubbed(): Promise<never> {
  throw new Error('Pass this auth action to TestAuthProvider to exercise it.');
}

function testPrincipal({
  role,
  workspaceId = 'w',
  workspaceName = 'Workspace',
  principal,
}: TestUser): Principal {
  const workspace = {
    id: workspaceId,
    name: workspaceName,
    slug: 'workspace',
    role: role ?? 'viewer',
  };
  return {
    id: 'person',
    display_name: 'Person',
    email: 'person@example.com',
    principal_type: 'user',
    platform_roles: [],
    roles: [],
    active_workspace: workspace,
    workspaces: [workspace],
    context_required: false,
    demo: false,
    example_workspace_id: null,
    ...principal,
  };
}

function testCurrentUser(user: TestUser = {}): CurrentUser {
  // With no workspace open, capability reads stay off and a test need not answer them.
  const principal =
    user.principal || (user.principal !== null && (user.role || user.workspaceId))
      ? testPrincipal(user)
      : null;
  return {
    scopeKey: 'person:workspace',
    isLoading: false,
    isSwitching: false,
    isAuthenticated: true,
    isWorkspaceReady: true,
    activeDevPersona: null,
    devPersonaSelectionEnabled: false,
    hasRole: (role) => principal?.roles.includes(role) ?? false,
    selectDevPersona: notStubbed,
    selectWorkspace: notStubbed,
    recoverLostWorkspace: notStubbed,
    signIn: () => undefined,
    signOut: notStubbed,
    retry: () => undefined,
    error: null,
    ...user,
    principal,
  };
}

/**
 * Supplies the real `useCurrentUser` with a signed-in user, in place of mocking its module.
 * Without `auth` it keeps the user of an enclosing provider.
 */
export function TestAuthProvider({ auth, children }: { auth?: TestAuth; children?: ReactNode }) {
  const outer = useContext(AuthContext);
  const user = typeof auth === 'function' ? auth() : auth;
  const value = user || !outer ? testCurrentUser(user) : outer;
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** A `wrapper` for a bare `render` or `renderHook` whose subject reads the signed-in user. */
export function signedIn(auth?: TestAuth) {
  return function SignedIn({ children }: { children: ReactNode }) {
    return <TestAuthProvider auth={auth}>{children}</TestAuthProvider>;
  };
}
