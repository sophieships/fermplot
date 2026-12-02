'use client';

import { Link } from '@tanstack/react-router';
import { useId } from 'react';
import { Alert, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useCurrentUser } from '@/providers/auth-provider';

export function DemoBanner(): React.ReactElement | null {
  const { principal } = useCurrentUser();
  const titleId = useId();
  if (principal?.demo !== true) return null;
  return (
    <div className="px-4 pt-6 lg:px-6 2xl:px-8">
      <Alert
        aria-labelledby={titleId}
        className="flex flex-wrap items-center justify-between gap-3 p-3"
      >
        <AlertTitle id={titleId}>Demo workspace: read-only, simulated data.</AlertTitle>
        <Button variant="outline" size="sm" asChild>
          <Link to="/request-access">Request access</Link>
        </Button>
      </Alert>
    </div>
  );
}
