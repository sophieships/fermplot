import { Link } from '@tanstack/react-router';
import { useId } from 'react';
import { Alert, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useCurrentUser } from '@/providers/auth-provider';

export function DemoBanner(): React.ReactElement | null {
  const { principal } = useCurrentUser();
  const titleId = useId();
  if (principal?.demo !== true) return null;
  const workspace = principal.active_workspace;
  return (
    <div className="px-4 pt-6 lg:px-6 2xl:px-8">
      <Alert aria-labelledby={titleId} layout="row" size="sm" className="flex-wrap justify-between">
        <AlertTitle id={titleId}>
          {workspace?.dataset_citation
            ? `${workspace.name} is read-only.`
            : 'Demo workspace: read-only, simulated data.'}
        </AlertTitle>
        <Button variant="outline" size="sm" asChild>
          <Link to="/request-access">Request access</Link>
        </Button>
      </Alert>
    </div>
  );
}
