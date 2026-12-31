import { lazy, Suspense, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';

import type { TargetRun } from './reference-view';

const ReferenceView = lazy(() => import('./reference-view'));

export function ReferenceRuns({ runs }: { runs: readonly TargetRun[] }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="secondary" size="sm">
          Reference runs
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-4xl"
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogHeader reserveCloseSpace>
          <DialogTitle>Reference runs</DialogTitle>
          <DialogDescription className="sr-only">
            Compare one run with a saved range or choose runs for a new set.
          </DialogDescription>
        </DialogHeader>
        <Suspense fallback="Loading reference sets…">
          {open && <ReferenceView runs={runs} />}
        </Suspense>
      </DialogContent>
    </Dialog>
  );
}
