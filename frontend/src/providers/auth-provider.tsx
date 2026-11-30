'use client';

import { useQueryClient } from '@tanstack/react-query';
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
import { usePathname, useRouter, useSearchParams } from '@/lib/navigation';
import { removeSignedInStorage } from '@/lib/storage';
import type { Principal, WorkspaceAccess } from '@/lib/validation/auth.schema';
import type { UserRole } from '@/lib/validation/user.schema';
import { workspaceSafeHref } from '@/lib/workspace-safe-href';
import {
  forgetLastPrincipal,
  forgetRememberedWorkspace,
  readRememberedSession,
  rememberPrincipal,
} from './remembered-workspace';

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
  recoverLostWorkspace: () => Promise<void>;
  signIn: (principal: Principal) => void;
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

function throwIfTransitionAborted(signal: AbortSignal): void {
  if (!signal.aborted) return;
  throw signal.reason instanceof Error
    ? signal.reason
    : new DOMException('Workspace transition cancelled', 'AbortError');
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

// Holds the transition lock between `retry` and the identity load it schedules.
const retryTransition = {};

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
  // The operation holding the scope-transition lock: a scope transition's controller, a
  // retry waiting for its identity load, or that load's controller. Only the holder
  // releases it, so a superseded load cannot leave it held and an old completion cannot
  // release a newer transition.
  const transitionOwnerRef = useRef<object | null>(null);
  const scopeTransitionControllerRef = useRef<AbortController | null>(null);
  const currentRouteRef = useRef<ObservedRoute>({ pathname, href: pathname });
  const pendingScopeTransitionRef = useRef<PendingScopeTransition | null>(null);
  // Read through a ref so the identity-load effect keeps its dependency list: a router
  // whose identity changes per render (some test doubles) must not re-run the load.
  const routerRef = useRef(router);
  routerRef.current = router;
  // Lets signIn cancel the mount-time load: on /login it 401s, and its rejection must
  // not land after sign-in and wipe the principal back out.
  const identityLoadControllerRef = useRef<AbortController | null>(null);

  const releaseTransition = useCallback((owner: object) => {
    if (transitionOwnerRef.current === owner) transitionOwnerRef.current = null;
  }, []);

  const applyPrincipal = useCallback((resolvedPrincipal: Principal) => {
    const ownWorkspaces = resolvedPrincipal.workspaces.filter(
      (workspace) => workspace.id !== resolvedPrincipal.example_workspace_id
    );
    const ownWorkspace = ownWorkspaces[0];
    const nextPrincipal =
      !resolvedPrincipal.active_workspace &&
      resolvedPrincipal.principal_type === 'user' &&
      !resolvedPrincipal.demo &&
      resolvedPrincipal.workspaces.length === 2 &&
      ownWorkspaces.length === 1 &&
      ownWorkspace?.role === 'admin'
        ? { ...resolvedPrincipal, active_workspace: ownWorkspace, context_required: false }
        : resolvedPrincipal;
    apiClient.setActiveWorkspace(nextPrincipal.active_workspace?.id ?? null);
    rememberPrincipal(nextPrincipal);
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
   * Resolve the signed-in principal with its remembered workspace active, in one request.
   * A stale pointer is a 404 (ownership contract) or 422; it is forgotten and the request
   * retried without the header.
   */
  const resolvePrincipal = useCallback(async (signal: AbortSignal) => {
    const remembered = readRememberedSession();
    if (remembered) {
      try {
        const rememberedPrincipal = await authAPI.me(remembered.workspaceId, { signal });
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
    return authAPI.me(null, { signal });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    identityLoadControllerRef.current = controller;
    if (transitionOwnerRef.current === retryTransition) {
      transitionOwnerRef.current = controller;
    }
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
          // Under cookie sessions a 401 here is "not signed in". The API client usually
          // redirects first after a refused refresh; this covers the case where it did not.
          removeSignedInStorage();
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
          releaseTransition(controller);
          setIsLoading(false);
        }
      });

    return () => {
      controller.abort();
      // A re-run (Strict Mode remount) hands the retry's lock to the next load.
      if (transitionOwnerRef.current === controller) {
        transitionOwnerRef.current = retryTransition;
      }
      if (identityLoadControllerRef.current === controller) {
        identityLoadControllerRef.current = null;
      }
    };
  }, [applyPrincipal, releaseTransition, reloadToken, resolvePrincipal]);

  const signIn = useCallback(
    (nextPrincipal: Principal) => {
      const identityLoad = identityLoadControllerRef.current;
      if (identityLoad) {
        identityLoad.abort(new DOMException('Superseded by sign-in', 'AbortError'));
        releaseTransition(identityLoad);
      }
      identityLoadControllerRef.current = null;
      setError(null);
      applyPrincipal(nextPrincipal);
      setIsLoading(false);
    },
    [applyPrincipal, releaseTransition]
  );

  const signOut = useCallback(async () => {
    const previousPrincipal = principal;
    try {
      await authAPI.logout();
    } catch (logoutError) {
      // Keep local state: clearing it while the cookies survive would show "signed out"
      // in the UI while the next navigation carries the cookie straight back in.
      logError(logoutError, { context: 'auth', operation: 'signOut' });
      toast.error("Couldn't sign out — try again.");
      return;
    }
    apiClient.setActiveWorkspace(null);
    if (previousPrincipal) {
      forgetRememberedWorkspace(previousPrincipal.id);
    }
    removeSignedInStorage();
    await queryClient.cancelQueries();
    queryClient.removeQueries();
    setPrincipal(null);
    setError(null);
    router.replace('/login');
  }, [principal, queryClient, router]);

  const recoverLostWorkspace = useCallback(async () => {
    if (!principal || transitionOwnerRef.current) return;
    const controller = new AbortController();
    transitionOwnerRef.current = controller;
    scopeTransitionControllerRef.current = controller;
    forgetRememberedWorkspace(principal.id);
    apiClient.setActiveWorkspace(null);
    setIsSwitching(true);
    setError(null);
    try {
      await clearWorkspaceState(principal.active_workspace?.id, controller.signal);
      const nextPrincipal = await authAPI.me(null, { signal: controller.signal });
      throwIfTransitionAborted(controller.signal);
      if (nextPrincipal.workspaces.length === 0) {
        applyPrincipal(nextPrincipal);
        await signOut();
        return;
      }
      await activatePrincipal(nextPrincipal);
    } catch (recoveryError) {
      if (controller.signal.aborted) return;
      if (isAPIError(recoveryError) && recoveryError.status === 401) {
        setPrincipal(null);
        if (sessionAuthEnabled()) router.replace('/login');
        return;
      }
      setError(
        recoveryError instanceof Error ? recoveryError : new Error('Unable to load identity')
      );
    } finally {
      if (scopeTransitionControllerRef.current === controller) {
        scopeTransitionControllerRef.current = null;
        releaseTransition(controller);
        setIsSwitching(false);
      }
    }
  }, [
    activatePrincipal,
    applyPrincipal,
    clearWorkspaceState,
    principal,
    releaseTransition,
    router,
    signOut,
  ]);

  const selectWorkspace = useCallback(
    async (workspaceId: string) => {
      if (!principal || transitionOwnerRef.current) return;
      const controller = new AbortController();
      transitionOwnerRef.current = controller;
      scopeTransitionControllerRef.current = controller;
      setIsSwitching(true);
      setError(null);
      try {
        const validatedPrincipal = await authAPI.me(workspaceId, {
          signal: controller.signal,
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
          releaseTransition(controller);
          setIsSwitching(false);
        }
      }
    },
    [activatePrincipal, clearWorkspaceState, principal, releaseTransition]
  );

  const selectDevPersona = useCallback(
    async (personaKey: DevPersonaKey) => {
      if (!devPersonaSelectionEnabled) {
        throw new Error('Development persona selection is disabled');
      }
      if (
        !principal ||
        transitionOwnerRef.current ||
        devPersonaKeyForPrincipal(principal.id) === personaKey
      ) {
        return;
      }

      const controller = new AbortController();
      transitionOwnerRef.current = controller;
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
          releaseTransition(controller);
          setIsSwitching(false);
        }
      }
    },
    [activatePrincipal, clearWorkspaceState, principal, releaseTransition, resolvePrincipal]
  );

  const retry = useCallback(() => {
    if (transitionOwnerRef.current) return;
    transitionOwnerRef.current = retryTransition;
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
      recoverLostWorkspace,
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
      recoverLostWorkspace,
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
