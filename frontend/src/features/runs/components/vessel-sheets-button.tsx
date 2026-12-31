import { IconPrinter } from '@tabler/icons-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { dynamic } from '@/lib/dynamic';
import { useCurrentUser } from '@/providers/auth-provider';

const VesselSheets = dynamic(() => import('./vessel-sheets'), {
  loading: () => <span role="status">Opening…</span>,
});

export function VesselSheetsButton({ ids }: { ids: readonly string[] }) {
  const { scopeKey } = useCurrentUser();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <IconPrinter aria-hidden />
        Print vessel sheets
      </Button>
      {open && <VesselSheets key={scopeKey} ids={ids} close={() => setOpen(false)} />}
    </>
  );
}
