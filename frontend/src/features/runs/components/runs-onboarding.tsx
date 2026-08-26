'use client';

import { IconUpload, IconWaveSine } from '@tabler/icons-react';
import Link from 'next/link';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

/** The path from a file to a plot, in the order it happens. */
const STEPS = [
  {
    title: 'Upload a CSV',
    detail: 'Bioreactor or AMBR export, up to 2 GB.',
  },
  {
    title: 'Review mappings',
    detail: 'Confirm the columns, units and valid ranges.',
  },
  {
    title: 'Plot, compare, analyse',
    detail: 'Open the run, or put several side by side.',
  },
] as const;

/**
 * What the runs library says to a workspace that has never ingested anything.
 *
 * Different from "no runs match these filters" in kind, not degree: filtered-to-nothing is
 * a search problem whose only useful action is to undo the filters, and an empty workspace
 * is an onboarding problem whose only useful action is to bring data in. This one replaces
 * the table — there is nothing to filter, so the filter bar and the density control are
 * not shown either.
 */
export function RunsOnboarding() {
  return (
    <EmptyState
      className="bg-card gap-2 rounded-lg border border-dashed px-6 pt-[34px] pb-[30px]"
      icon={IconWaveSine}
      title="No runs yet"
      description="A run is one bioreactor or AMBR CSV export, ingested and mapped to metrics. Three steps from a file to a plot."
      action={
        // The page's single `--cta`. In every other state the header owns it; here the
        // header has nothing to point at, so the empty state does.
        <Button variant="cta" asChild>
          <Link href="/upload">
            <IconUpload aria-hidden="true" className="size-4" />
            Upload a CSV
          </Link>
        </Button>
      }
    >
      <ol className="mt-1 flex flex-wrap items-stretch justify-center gap-2">
        {STEPS.map((step, index) => (
          <li
            key={step.title}
            className="bg-background flex w-59 items-start gap-2.5 rounded-md border px-3 py-2.5 text-left"
          >
            <span className="bg-secondary text-muted-foreground flex size-5 shrink-0 items-center justify-center rounded font-mono text-xs">
              {index + 1}
            </span>
            <span>
              <span className="block text-sm leading-tight font-medium">{step.title}</span>
              <span className="text-muted-foreground mt-0.5 block text-xs">{step.detail}</span>
            </span>
          </li>
        ))}
      </ol>
    </EmptyState>
  );
}
