'use client';

import Link from 'next/link';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { useExperiment } from '@/features/runs/hooks/use-experiments';
import { experimentIdLabel } from '@/features/runs/lib/run-utils';

export function ExperimentLink({ experimentId }: { experimentId: string }) {
  const { data: experiment } = useExperiment(experimentId);
  const link = (
    <Link
      href={`/runs?experiment_id=${encodeURIComponent(experimentId)}`}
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
          {experiment.run_count} {experiment.run_count === 1 ? 'run' : 'runs'}
        </span>
      </TooltipContent>
    </Tooltip>
  );
}
