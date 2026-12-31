import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { dynamic } from '@/lib/dynamic';
import type { ChosenRun } from '../lib/layout-split';

const SplitPlaceDialog = dynamic(
  () => import('./layout-review-split-place').then((module) => module.SplitPlaceDialog),
  { loading: () => <span role="status">Loading runs…</span> }
);

export function ExistingRunChoice({
  run,
  disabled,
  onChange,
}: {
  run: ChosenRun | null;
  disabled: boolean;
  onChange: (run: ChosenRun | null) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2 text-sm">
      {run && <strong>Upload to {run.name}</strong>}
      <Button variant="outline" size="sm" disabled={disabled} onClick={() => setOpen(true)}>
        {run ? 'Change run' : 'Choose existing run'}
      </Button>
      {run && (
        <Button variant="ghost" size="sm" disabled={disabled} onClick={() => onChange(null)}>
          New run
        </Button>
      )}
      {open && (
        <SplitPlaceDialog
          picking={{ kind: 'run', label: 'this upload' }}
          onClose={() => setOpen(false)}
          onChoose={(_, place) => {
            if (place.kind === 'run') onChange(place.run);
            setOpen(false);
          }}
        />
      )}
    </div>
  );
}
