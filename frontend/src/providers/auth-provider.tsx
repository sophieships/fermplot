'use client';

import { createContext, useContext, useEffect, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { authAPI } from '@/lib/api/endpoints/auth';
import { logError } from '@/lib/error-utils';
import type { Principal } from '@/lib/validation/auth.schema';

interface CurrentUser {
  principal: Principal | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  hasRole: (role: string) => boolean;
  error: Error | null;
}

const AuthContext = createContext<CurrentUser | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const {
    data: principal,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['auth', 'me'],
    queryFn: () => authAPI.me(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  });

  // Log auth errors (but not 401s, which are expected for unauthenticated users)
  useEffect(() => {
    if (error && error.message !== 'Unauthorized') {
      logError(error, { context: 'auth', operation: 'fetchCurrentUser' });
    }
  }, [error]);

  const value: CurrentUser = useMemo(
    () => ({
      principal: principal ?? null,
      isLoading,
      isAuthenticated: Boolean(principal),
      hasRole: (role: string) => principal?.roles.includes(role) ?? false,
      error: error as Error | null,
    }),
    [principal, isLoading, error]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useCurrentUser(): CurrentUser {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useCurrentUser must be used within AuthProvider');
  }
  return context;
}
