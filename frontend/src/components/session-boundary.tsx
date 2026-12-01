'use client';

import { useLocation, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef } from 'react';
import { PageContainer } from '@/components/page-container';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { useSessionRevocation } from '@/hooks/use-session-revocation';
import { isAuthRoute, loginHref, sessionAuthEnabled } from '@/lib/api/auth-session';
import { useCurrentUser } from '@/providers/auth-provider';

export function SessionBoundary({ children }: { children: React.ReactNode }): React.ReactElement {
  const { revoked, settle } = useSessionRevocation();
  const { principal, isLoading, error, recoverLostWorkspace } = useCurrentUser();
  const navigate = useNavigate();
  const pathname = useLocation({ select: (location) => location.pathname });
  const search = useLocation({ select: (location) => location.searchStr });
  // Read through a ref so only entering a page redirects: the identity load and sign-out each
  // send the browser to sign-in themselves, and sign-out's target carries no `next`.
  const signedOutRef = useRef(false);
  signedOutRef.current = sessionAuthEnabled() && !isLoading && principal === null && error === null;

  useEffect(() => {
    if (signedOutRef.current && !isAuthRoute(pathname)) {
      void navigate({ href: loginHref(pathname + search), replace: true });
    }
  }, [pathname, search, navigate]);

  // Read through a ref: recovery replaces the principal and with it this callback, and
  // re-running the effect for that would start a second recovery.
  const recoverRef = useRef(recoverLostWorkspace);
  recoverRef.current = recoverLostWorkspace;

  useEffect(() => {
    if (revoked === 'session') void navigate({ to: '/login', replace: true });
    if (revoked === 'workspace') void recoverRef.current().finally(settle);
  }, [revoked, navigate, settle]);

  if (revoked === 'session') {
    return (
      <PageContainer>
        <Alert variant="warning">
          <AlertTitle>Your session or workspace access has ended.</AlertTitle>
          <AlertDescription>Returning to sign in…</AlertDescription>
        </Alert>
      </PageContainer>
    );
  }
  if (revoked === 'workspace') {
    return (
      <PageContainer>
        <Alert variant="warning">
          <AlertTitle>Your workspace access has ended.</AlertTitle>
        </Alert>
      </PageContainer>
    );
  }
  return <>{children}</>;
}
