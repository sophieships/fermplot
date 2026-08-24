'use client';

import { useQueryClient } from '@tanstack/react-query';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import {
  createContext,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { toast } from 'sonner';
import { isAuthRoute, loginHref, sessionAuthEnabled } from '@/lib/api/auth-session';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import { isAPIError } from '@/lib/api/errors';
import {
  type DevPersonaKey,
  devPersonaKeyForPrincipal,
  devPersonaSelectionEnabled,
  setDevPersonaCookie,
} from '@/lib/dev-auth';
import { logError } from '@/lib/error-utils';
import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';
import type { UserRole } from '@/lib/validation/user.schema';

interface CurrentUser {
  principal: Principal | null;
  isLoading: boolean;
  isSwitching: boolean;
  isAuthenticated: boolean;
  isWorkspaceReady: boolean;
  activeDevPersona: DevPersonaKey | null;
  devPersonaSelectionEnabled: boolean;
  scopeKey: string;
  hasRole: (role: UserRole) => boolean;
  selectDevPersona: (personaKey: DevPersonaKey) => Promise<void>;
  selectWorkspace: (workspaceId: string) => Promise<void>;
  /** Seed the provider with a principal the sign-in or invite flow just received. */
  signIn: (principal: Principal) => void;
  /** End the session: clear the cookies server-side and every local trace, then go to /login. */
  signOut: () => Promise<void>;
  retry: () => void;
  error: Error | null;
}

const AuthContext = createContext<CurrentUser | null>(null);

interface PendingScopeTransition {
  principal: Principal;
  targetHref: string;
  resolve: () => void;
  reject: (error: Error) => void;
}

interface ObservedRoute {
  pathname: string;
  href: string;
}

function workspaceSafeHref(pathname: string): string | null {
  if (pathname === '/runs') return '/runs';
  if (pathname.startsWith('/runs/')) return '/runs';
  if (pathname === '/analytics/compare') return '/analytics/compare';
  if (pathname === '/analytics') return '/analytics';
  return null;
}

function RouteObserver({
  onChange,
  routeRef,
}: {
  onChange: (href: string) => void;
  routeRef: { current: ObservedRoute };
}) {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const href = searchParams.size > 0 ? `${pathname}?${searchParams.toString()}` : pathname;

  useLayoutEffect(() => {
    routeRef.current = { pathname, href };
    onChange(href);
  }, [href, onChange, pathname, routeRef]);

  return null;
}

function workspaceStorageKey(principalId: string): string {
  return `fermplot.workspace.${principalId}`;
}

/**
 * Which principal the per-principal entry above was last written for.
 *
 * The workspace is remembered per principal so one browser cannot carry a
 * workspace choice across accounts, but that keying alone forces two round
 * trips on every page load: ask /auth/me who you are, then ask it again with
 * the X-Workspace-ID it named. This pointer removes the first of those — the
 * mount-time load can put the header on its *first* request and let the server
 * be the judge, as it is for every other workspace-scoped call.
 */
const LAST_PRINCIPAL_STORAGE_KEY = 'fermplot.workspace.last-principal';

interface RememberedSession {
  principalId: string;
  workspaceId: string;
}

/** The principal and workspace last activated in this browser, if any. */
function readRememberedSession(): RememberedSession | null {
  try {
    const principalId = localStorage.getItem(LAST_PRINCIPAL_STORAGE_KEY);
    if (!principalId) return null;
    const workspaceId = localStorage.getItem(workspaceStorageKey(principalId));
    return workspaceId ? { principalId, workspaceId } : null;
  } catch {
    return null;
  }
}

function throwIfTransitionAborted(signal: AbortSignal): void {
  if (!signal.aborted) return;
  throw signal.reason instanceof Error
    ? signal.reason
    : new DOMException('Workspace transition cancelled', 'AbortError');
}

function rememberValidatedWorkspace(principal: Principal): void {
  if (!principal.active_workspace) return;
  try {
    localStorage.setItem(workspaceStorageKey(principal.id), principal.active_workspace.id);
    localStorage.setItem(LAST_PRINCIPAL_STORAGE_KEY, principal.id);
  } catch {
    // Storage can be unavailable in private or restricted browser contexts.
  }
}

/**
 * Drop the pointer, leaving the per-principal entries alone.
 *
 * For when the pointer turns out to name someone other than whoever the
 * cookies now sign in — a development-persona switch, or a second account in
 * the same browser. The pointer is wrong; the workspace the named principal
 * chose is still theirs and is still right when they come back.
 */
function forgetLastPrincipal(): void {
  try {
    localStorage.removeItem(LAST_PRINCIPAL_STORAGE_KEY);
  } catch {
    // Storage can be unavailable in private or restricted browser contexts.
  }
}

function forgetRememberedWorkspace(principalId: string): void {
  try {
    localStorage.removeItem(workspaceStorageKey(principalId));
    if (localStorage.getItem(LAST_PRINCIPAL_STORAGE_KEY) === principalId) {
      localStorage.removeItem(LAST_PRINCIPAL_STORAGE_KEY);
    }
  } catch {
    // Storage can be unavailable in private or restricted browser contexts.
  }
}

function isValidatedWorkspace(
  principal: Principal,
  principalId: string,
  workspaceId: string
): principal is Principal & { active_workspace: WorkspaceAccess } {
  return (
    principal.id === principalId &&
    principal.active_workspace?.id === workspaceId &&
    principal.workspaces.some((workspace) => workspace.id === workspaceId)
  );
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [principal, setPrincipal] = useState<Principal | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isSwitching, setIsSwitching] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [observedHref, setObservedHref] = useState<string | null>(null);
  const [pendingScopeTransition, setPendingScopeTransition] =
    useState<PendingScopeTransition | null>(null);
  const transitionInProgressRef = useRef(false);
  const scopeTransitionControllerRef = useRef<AbortController | null>(null);
  const currentRouteRef = useRef<ObservedRoute>({ pathname, href: pathname });
  const pendingScopeTransitionRef = useRef<PendingScopeTransition | null>(null);
  // Read through a ref inside the identity-load effect so that effect keeps its
  // original dependency list: a router whose identity changes per render (as
  // some test doubles do) must not re-run the identity load.
  const routerRef = useRef(router);
  routerRef.current = router;
  // The mount-time identity load, so signIn can cancel it: on /login that load
  // 401s, and its rejection must not land after a sign-in has seeded the
  // session and wipe the principal back out.
  const identityLoadControllerRef = useRef<AbortController | null>(null);

  const applyPrincipal = useCallback((nextPrincipal: Principal) => {
    apiClient.setActiveWorkspace(nextPrincipal.active_workspace?.id ?? null);
    rememberValidatedWorkspace(nextPrincipal);
    setPrincipal(nextPrincipal);
  }, []);

  const clearWorkspaceState = useCallback(
    async (previousWorkspaceId: string | undefined, signal: AbortSignal) => {
      if (previousWorkspaceId) {
        apiClient.cancelWorkspaceRequests(previousWorkspaceId);
      }
      await queryClient.cancelQueries();
      throwIfTransitionAborted(signal);
      queryClient.removeQueries();
    },
    [queryClient]
  );

  const activatePrincipal = useCallback(
    async (nextPrincipal: Principal): Promise<void> => {
      const currentRoute = currentRouteRef.current;
      const targetHref = workspaceSafeHref(currentRoute.pathname);
      if (
        !targetHref ||
        (currentRoute.pathname === targetHref && currentRoute.href === targetHref)
      ) {
        applyPrincipal(nextPrincipal);
        return;
      }

      await new Promise<void>((resolve, reject) => {
        const transition = {
          principal: nextPrincipal,
          targetHref,
          resolve,
          reject,
        };
        pendingScopeTransitionRef.current = transition;
        setPendingScopeTransition(transition);
        try {
          router.replace(targetHref);
        } catch (navigationError) {
          pendingScopeTransitionRef.current = null;
          setPendingScopeTransition(null);
          reject(
            navigationError instanceof Error
              ? navigationError
              : new Error('Unable to start workspace navigation')
          );
        }
      });
    },
    [applyPrincipal, router]
  );

  useEffect(() => {
    if (!pendingScopeTransition || observedHref !== pendingScopeTransition.targetHref) return;
    applyPrincipal(pendingScopeTransition.principal);
    pendingScopeTransition.resolve();
    if (pendingScopeTransitionRef.current === pendingScopeTransition) {
      pendingScopeTransitionRef.current = null;
    }
    setPendingScopeTransition(null);
  }, [applyPrincipal, observedHref, pendingScopeTransition]);

  useEffect(() => {
    if (!pendingScopeTransition) return;
    const timeoutId = setTimeout(() => {
      pendingScopeTransition.reject(new Error('Unable to complete workspace navigation'));
      if (pendingScopeTransitionRef.current === pendingScopeTransition) {
        pendingScopeTransitionRef.current = null;
      }
      setPendingScopeTransition(null);
    }, 5000);
    return () => clearTimeout(timeoutId);
  }, [pendingScopeTransition]);

  useEffect(
    () => () => {
      const transitionController = scopeTransitionControllerRef.current;
      scopeTransitionControllerRef.current = null;
      transitionController?.abort(new DOMException('Workspace transition cancelled', 'AbortError'));
      const pendingTransition = pendingScopeTransitionRef.current;
      if (!pendingTransition) return;
      pendingScopeTransitionRef.current = null;
      pendingTransition.reject(new DOMException('Workspace navigation cancelled', 'AbortError'));
    },
    []
  );

  /**
   * Resolve the signed-in principal, with its remembered workspace already active.
   *
   * One request in the settled case. The remembered choice goes out as
   * `X-Workspace-ID` on the first `/auth/me`, and the answer is accepted only
   * when the server confirms all three things that matter — same principal,
   * that workspace active, that workspace in the memberships it just listed.
   * The pair of requests this used to make (who am I, then who am I *there*)
   * ran on every page load and asked the server to re-state, in its first
   * answer, a membership rule it enforces on the second anyway.
   *
   * A stale pointer costs the second request, not correctness: an unknown or
   * no-longer-member workspace is a 404 by the ownership contract and a
   * malformed one a 422, and either is forgotten and retried without a header.
   */
  const resolvePrincipal = useCallback(async (signal: AbortSignal) => {
    const remembered = readRememberedSession();
    if (remembered) {
      try {
        const rememberedPrincipal = await authAPI.me(remembered.workspaceId, {
          signal,
          retry: { times: 1 },
        });
        if (
          isValidatedWorkspace(rememberedPrincipal, remembered.principalId, remembered.workspaceId)
        ) {
          return rememberedPrincipal;
        }
        if (rememberedPrincipal.id === remembered.principalId) {
          forgetRememberedWorkspace(remembered.principalId);
        } else {
          forgetLastPrincipal();
        }
      } catch (validationError) {
        if (
          !isAPIError(validationError) ||
          (validationError.status !== 404 && validationError.status !== 422)
        ) {
          throw validationError;
        }
        forgetRememberedWorkspace(remembered.principalId);
      }
    }
    return authAPI.me(null, { signal, retry: { times: 1 } });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    identityLoadControllerRef.current = controller;
    apiClient.setActiveWorkspace(null);
    setIsLoading(true);
    setError(null);

    resolvePrincipal(controller.signal)
      .then((nextPrincipal) => {
        if (!controller.signal.aborted) applyPrincipal(nextPrincipal);
      })
      .catch((loadError: unknown) => {
        if (controller.signal.aborted) return;
        apiClient.setActiveWorkspace(null);
        setPrincipal(null);
        if (isAPIError(loadError) && loadError.status === 401) {
          // Under cookie sessions a 401 here means "not signed in", and the
          // only useful thing to do with that on a workspace route is to go and
          // sign in — leaving a blank "Not signed in" shell was the pre-login
          // behaviour. The API client usually gets there first with a hard
          // navigation after a refused refresh; this covers the case where it
          // did not. Other modes keep the quiet unauthenticated state.
          const route = currentRouteRef.current;
          if (sessionAuthEnabled() && !isAuthRoute(route.pathname)) {
            routerRef.current.replace(loginHref(route.href));
          }
          return;
        }
        const normalizedError =
          loadError instanceof Error ? loadError : new Error('Unable to load identity');
        setError(normalizedError);
        logError(normalizedError, {
          context: 'auth',
          operation: 'fetchCurrentUser',
          attempt: reloadToken + 1,
        });
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          transitionInProgressRef.current = false;
          setIsLoading(false);
        }
      });

    return () => {
      controller.abort();
      if (identityLoadControllerRef.current === controller) {
        identityLoadControllerRef.current = null;
      }
    };
  }, [applyPrincipal, reloadToken, resolvePrincipal]);

  const signIn = useCallback(
    (nextPrincipal: Principal) => {
      // No /auth/me round trip: login and accept-invite already return the
      // resolved principal, and the cookies they set are what the next request
      // will carry.
      identityLoadControllerRef.current?.abort(
        new DOMException('Superseded by sign-in', 'AbortError')
      );
      identityLoadControllerRef.current = null;
      setError(null);
      applyPrincipal(nextPrincipal);
      setIsLoading(false);
    },
    [applyPrincipal]
  );

  const signOut = useCallback(async () => {
    const previousPrincipal = principal;
    try {
      await authAPI.logout();
    } catch (logoutError) {
      // Keep the session. Clearing local state while the cookies survive would
      // leave the person "signed out" in the UI but signed in to the server —
      // the next navigation would carry the cookie straight back in.
      logError(logoutError, { context: 'auth', operation: 'signOut' });
      toast.error("Couldn't sign out — try again.");
      return;
    }
    apiClient.setActiveWorkspace(null);
    if (previousPrincipal) {
      forgetRememberedWorkspace(previousPrincipal.id);
    }
    await queryClient.cancelQueries();
    queryClient.removeQueries();
    setPrincipal(null);
    setError(null);
    router.replace('/login');
  }, [principal, queryClient, router]);

  const selectWorkspace = useCallback(
    async (workspaceId: string) => {
      if (!principal || transitionInProgressRef.current) return;
      transitionInProgressRef.current = true;
      const controller = new AbortController();
      scopeTransitionControllerRef.current = controller;
      setIsSwitching(true);
      setError(null);
      try {
        const validatedPrincipal = await authAPI.me(workspaceId, {
          signal: controller.signal,
          retry: { times: 1 },
        });
        throwIfTransitionAborted(controller.signal);
        if (!isValidatedWorkspace(validatedPrincipal, principal.id, workspaceId)) {
          throw new Error('Workspace validation returned an inconsistent principal');
        }
        await clearWorkspaceState(principal.active_workspace?.id, controller.signal);
        throwIfTransitionAborted(controller.signal);
        await activatePrincipal(validatedPrincipal);
      } catch (selectionError) {
        const normalizedError =
          selectionError instanceof Error
            ? selectionError
            : new Error('Unable to switch workspace');
        if (!controller.signal.aborted) {
          setError(normalizedError);
        }
        throw normalizedError;
      } finally {
        if (scopeTransitionControllerRef.current === controller) {
          scopeTransitionControllerRef.current = null;
          transitionInProgressRef.current = false;
          setIsSwitching(false);
        }
      }
    },
    [activatePrincipal, clearWorkspaceState, principal]
  );

  const selectDevPersona = useCallback(
    async (personaKey: DevPersonaKey) => {
      if (!devPersonaSelectionEnabled) {
        throw new Error('Development persona selection is disabled');
      }
      if (
        !principal ||
        transitionInProgressRef.current ||
        devPersonaKeyForPrincipal(principal.id) === personaKey
      ) {
        return;
      }

      transitionInProgressRef.current = true;
      const controller = new AbortController();
      scopeTransitionControllerRef.current = controller;
      const previousPersonaKey = devPersonaKeyForPrincipal(principal.id);
      setIsSwitching(true);
      setError(null);
      setDevPersonaCookie(personaKey);
      try {
        const nextPrincipal = await resolvePrincipal(controller.signal);
        throwIfTransitionAborted(controller.signal);
        if (devPersonaKeyForPrincipal(nextPrincipal.id) !== personaKey) {
          throw new Error('Persona validation returned an inconsistent principal');
        }
        await clearWorkspaceState(principal.active_workspace?.id, controller.signal);
        throwIfTransitionAborted(controller.signal);
        await activatePrincipal(nextPrincipal);
      } catch (selectionError) {
        if (previousPersonaKey) {
          setDevPersonaCookie(previousPersonaKey);
        }
        const normalizedError =
          selectionError instanceof Error
            ? selectionError
            : new Error('Unable to switch development persona');
        if (!controller.signal.aborted) {
          setError(normalizedError);
        }
        throw normalizedError;
      } finally {
        if (scopeTransitionControllerRef.current === controller) {
          scopeTransitionControllerRef.current = null;
          transitionInProgressRef.current = false;
          setIsSwitching(false);
        }
      }
    },
    [activatePrincipal, clearWorkspaceState, principal, resolvePrincipal]
  );

  const retry = useCallback(() => {
    if (transitionInProgressRef.current) return;
    transitionInProgressRef.current = true;
    setReloadToken((current) => current + 1);
  }, []);

  const value: CurrentUser = useMemo(
    () => ({
      principal,
      isLoading,
      isSwitching,
      isAuthenticated: Boolean(principal),
      isWorkspaceReady: Boolean(principal?.active_workspace),
      activeDevPersona:
        devPersonaSelectionEnabled && principal ? devPersonaKeyForPrincipal(principal.id) : null,
      devPersonaSelectionEnabled,
      scopeKey: principal
        ? `${principal.id}:${principal.active_workspace?.id ?? 'context-required'}`
        : 'anonymous',
      hasRole: (role: UserRole) => {
        if (error && !(isAPIError(error) && error.status === 401)) {
          console.warn('[Auth] hasRole called while auth error is pending:', error);
        }
        return principal?.roles.includes(role) ?? false;
      },
      selectDevPersona,
      selectWorkspace,
      signIn,
      signOut,
      retry,
      error,
    }),
    [
      principal,
      isLoading,
      isSwitching,
      selectDevPersona,
      selectWorkspace,
      signIn,
      signOut,
      retry,
      error,
    ]
  );

  return (
    <AuthContext.Provider value={value}>
      <Suspense fallback={null}>
        <RouteObserver onChange={setObservedHref} routeRef={currentRouteRef} />
      </Suspense>
      {children}
    </AuthContext.Provider>
  );
}

export function useCurrentUser(): CurrentUser {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useCurrentUser must be used within AuthProvider');
  }
  return context;
}
