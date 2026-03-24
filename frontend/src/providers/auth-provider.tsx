'use client';

import { createContext, useContext } from 'react';
import { useQuery } from '@tanstack/react-query';
import { authAPI } from '@/lib/api/endpoints/auth';
import type { Principal } from '@/lib/validation/auth.schema';

interface CurrentUser {
  principal: Principal | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  hasRole: (role: string) => boolean;
  error: Error | null;
}

const AuthContext = createContext<CurrentUser>({
  principal: null,
  isLoading: false,
  isAuthenticated: false,
  hasRole: () => false,
  error: null,
});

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

  const value: CurrentUser = {
    principal: principal ?? null,
    isLoading,
    isAuthenticated: Boolean(principal),
    hasRole: (role: string) => principal?.roles.includes(role) ?? false,
    error: error as Error | null,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useCurrentUser(): CurrentUser {
  return useContext(AuthContext);
}
