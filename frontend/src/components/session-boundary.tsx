'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { PageContainer } from '@/components/page-container';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { useSessionRevocation } from '@/hooks/use-session-revocation';

export function SessionBoundary({ children }: { children: React.ReactNode }): React.ReactElement {
  const revoked = useSessionRevocation();
  const router = useRouter();

  useEffect(() => {
    if (revoked) router.replace('/login');
  }, [revoked, router]);

  if (revoked) {
    return (
      <PageContainer>
        <Alert variant="warning">
          <AlertTitle>Your session or workspace access has ended.</AlertTitle>
          <AlertDescription>Returning to sign in…</AlertDescription>
        </Alert>
      </PageContainer>
    );
  }
  return <>{children}</>;
}
