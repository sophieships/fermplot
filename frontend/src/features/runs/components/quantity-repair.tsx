import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import type { components } from '@/lib/api/generated/openapi';
import { excludesAnalyticalSamples } from '@/lib/results-display';
import { RunOpeningAmountsDialog } from './run-opening-amounts-dialog';
import { RunSolutionsDialog } from './run-solutions-dialog';
import { RunVolumeDialog } from './run-volume-dialog';

export function QuantityRepair({
  runId,
  value,
}: {
  runId: string;
  value: components['schemas']['QuantityPreview']['value'];
}) {
  const [open, setOpen] = useState(false);
  const { reason } = value.result;
  if (
    reason === 'analytical_withdrawal_missing' ||
    reason === 'final_harvest_withdrawal_missing' ||
    ('inputs' in value &&
      (value.result.role === 'partial_harvest' ||
        (!reason && excludesAnalyticalSamples(value.result))))
  ) {
    return (
      <Link
        to="/runs/$id"
        params={{ id: runId }}
        search={{ tab: 'assays' }}
        className="text-sm underline underline-offset-4"
      >
        Review sample times and volumes
      </Link>
    );
  }
  if (!reason) return null;
  const role = 'inputs' in value ? value.result.role : null;
  if (reason === 'opening_amount_missing')
    return (
      <>
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          Enter opening amount
        </Button>
        {open && <RunOpeningAmountsDialog runId={runId} canEdit onClose={() => setOpen(false)} />}
      </>
    );
  if (reason === 'no_volume_channel' || (role?.includes('volume') && role !== 'sampled_volume'))
    return (
      <>
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          Set volume source
        </Button>
        <RunVolumeDialog runId={runId} open={open} onOpenChange={setOpen} />
      </>
    );
  if (
    role?.includes('solution') ||
    role?.includes('delivered') ||
    reason === 'non_positive_consumption'
  )
    return (
      <>
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          Review feeds and additions
        </Button>
        <RunSolutionsDialog runId={runId} open={open} onOpenChange={setOpen} />
      </>
    );
  const event = reason.includes('event') || reason.includes('harvest') || reason.includes('phase');
  return (
    <Link
      to="/runs/$id"
      params={{ id: runId }}
      search={{ tab: event ? 'events' : 'assays' }}
      className="text-sm underline underline-offset-4"
    >
      {event ? 'Review events and phases' : 'Review samples and assays'}
    </Link>
  );
}
