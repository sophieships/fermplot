'use client';

import { useState } from 'react';
import { Skeleton } from '@/components/ui/skeleton';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { dynamic } from '@/lib/dynamic';

const EffectsPlotPanels = dynamic(
  () => import('./results-effects-plot-panels').then((module) => module.EffectsPlotPanels),
  { loading: () => <Skeleton className="mt-3 h-60" /> }
);

interface PlotsProps {
  fit: EffectsFit;
  label: string;
  unit?: string;
}

export function ResultsEffectsPlots({
  defaultOpen,
  ...props
}: PlotsProps & { defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details
      className="rounded-md border p-3"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer rounded text-sm font-medium focus-visible:outline-2 focus-visible:outline-ring">
        Plots
      </summary>
      {open && <EffectsPlotPanels {...props} />}
    </details>
  );
}
