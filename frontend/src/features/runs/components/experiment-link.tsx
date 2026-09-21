'use client';

import Link from 'next/link';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { useExperiment } from '@/features/experiments/hooks/use-experiment';
import { experimentIdLabel } from '@/features/runs/lib/run-utils';
import { countLabel } from '@/lib/count-label';

export function ExperimentLink({ experimentId }: { experimentId: string }) {
  const { data: experiment } = useExperiment(experimentId);
  const link = (
    <Link
      href={`/experiments/${encodeURIComponent(experimentId)}`}
      className="text-primary underline underline-offset-4 hover:text-primary/80"
      data-testid="run-detail-experiment-link"
    >
      {experiment?.name.trim() || experimentIdLabel(experimentId)}
    </Link>
  );

  if (!experiment) return link;

  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent data-testid="run-detail-experiment-tooltip">
        {experiment.description && <span className="block max-w-xs">{experiment.description}</span>}
        <span className="block">
          {countLabel(experiment.run_count, 'run')}
        </span>
      </TooltipContent>
    </Tooltip>
  );
}
