'use client';

import { useEffect, useRef } from 'react';
import { PageContainer } from '@/components/page-container';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { useSessionRevocation } from '@/hooks/use-session-revocation';
import { useRouter } from '@/lib/navigation';
import { useCurrentUser } from '@/providers/auth-provider';

export function SessionBoundary({ children }: { children: React.ReactNode }): React.ReactElement {
  const { revoked, settle } = useSessionRevocation();
  const { recoverLostWorkspace } = useCurrentUser();
  const router = useRouter();
  // Read through a ref: recovery replaces the principal and with it this callback, and
  // re-running the effect for that would start a second recovery.
  const recoverRef = useRef(recoverLostWorkspace);
  recoverRef.current = recoverLostWorkspace;

  useEffect(() => {
    if (revoked === 'session') router.replace('/login');
    if (revoked === 'workspace') void recoverRef.current().finally(settle);
  }, [revoked, router, settle]);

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
