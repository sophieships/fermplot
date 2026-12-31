import { IconCopy } from '@tabler/icons-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { dynamic } from '@/lib/dynamic';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

const SetupDialog = dynamic(() => import('./run-setup-dialog'), {
  loading: () => <span role="status">Opening…</span>,
});

export function RunSetupButton({ runId, reload }: { runId?: string; reload?: () => void }) {
  const [open, setOpen] = useState(false);
  const { principal, scopeKey } = useCurrentUser();
  if (!permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist')) return null;
  const label = runId ? 'New run like this one' : 'Run templates';
  return (
    <>
      <Button size={runId ? 'sm' : 'default'} variant="outline" onClick={() => setOpen(true)}>
        <IconCopy aria-hidden="true" />
        {label}
      </Button>
      {open && (
        <SetupDialog
          key={scopeKey + runId}
          title={label}
          runId={runId}
          reload={reload}
          close={() => setOpen(false)}
        />
      )}
    </>
  );
}
