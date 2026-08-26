'use client';

import { IconArrowsLeftRight } from '@tabler/icons-react';
import { useRouter } from 'next/navigation';
import type * as React from 'react';
import { PageHeader } from '@/components/page-header';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ExperimentLink } from '@/features/runs/components/experiment-link';
import { ExportBundleDialog } from '@/features/runs/components/export-bundle-dialog';
import { RunActionsMenu } from '@/features/runs/components/run-actions-menu';
import { corpusValue } from '@/features/runs/lib/run-corpus';
import {
  formatDuration,
  formatRunTimestamp,
  runTimestampTitle,
} from '@/features/runs/lib/run-utils';
import { cn } from '@/lib/utils';
import type { RunDetail } from '@/lib/validation/runs.schema';

const MS_PER_HOUR = 3_600_000;

interface RunHeaderProps {
  run: RunDetail;
  /** The role on the active workspace, or undefined while it is unresolved. */
  workspaceRole: string | undefined;
  /** Called with the server's run after a rename or a restore. */
  onRunUpdated: (run: RunDetail) => void;
  onArchived: () => void;
}

/**
 * How long the run lasted, as the header says it: `13 d · 312 h`.
 *
 * Both forms, because they answer different questions — a campaign is planned in days and
 * a curve is read in elapsed hours, which is the unit of the x axis below. Null when the
 * run carries no pair of absolute timestamps to measure between.
 */
function runDuration(run: RunDetail): string | null {
  if (!run.run_start_ts_utc || !run.run_end_ts_utc) return null;
  const start = Date.parse(run.run_start_ts_utc);
  const end = Date.parse(run.run_end_ts_utc);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  const hours = (end - start) / MS_PER_HOUR;
  return hours >= 24 ? `${formatDuration(hours)} · ${hours.toFixed(0)} h` : formatDuration(hours);
}

/** One fact in the row under the title. `mono` marks a code or a quantity, never prose. */
interface RunFact {
  key: string;
  node: React.ReactNode;
  mono?: boolean;
  className?: string;
  testId?: string;
}

function runFacts(run: RunDetail): RunFact[] {
  const metadata = run.run_metadata;
  const scale = corpusValue(metadata, 'scale_l');
  const candidates: (RunFact | null)[] = [
    run.experiment_id
      ? {
          key: 'experiment',
          node: <ExperimentLink experimentId={run.experiment_id} />,
          // An experiment name is arbitrary and hyphen-free, so it breaks inside the fact
          // row rather than widening it past the page.
          className: 'min-w-0 max-w-full break-words [overflow-wrap:anywhere]',
          testId: 'run-detail-experiment-summary',
        }
      : null,
    { key: 'program', node: corpusValue(metadata, 'program'), mono: true },
    { key: 'site', node: corpusValue(metadata, 'site') },
    scale ? { key: 'scale', node: `${scale} L`, mono: true } : null,
    { key: 'organism', node: corpusValue(metadata, 'organism'), mono: true },
  ];
  // A run that carries none of the corpus facets — a hand-uploaded CSV — gets no fact row
  // at all rather than a line of separators.
  return candidates.filter((fact): fact is RunFact => fact !== null && fact.node !== null);
}

/**
 * The run's identity and the actions that operate on it.
 *
 * No orange: `--cta` is a screen's one campaign action, and everything here acts on a run
 * that already exists. The orange budget on this page is spent on the event rules, their
 * labels and the production phase band — all of them inside the chart frame.
 */
export function RunHeader({ run, workspaceRole, onRunUpdated, onArchived }: RunHeaderProps) {
  const router = useRouter();
  const facts = runFacts(run);
  // `title` carries the ISO 8601 instant with its offset; the visible value is the
  // reader's own clock. A rendered date is a claim only an offset can settle.
  const meta = [
    {
      label: 'Started',
      value: run.run_start_ts_utc ? formatRunTimestamp(run.run_start_ts_utc) : null,
      title: runTimestampTitle(run.run_start_ts_utc),
    },
    {
      label: 'Ended',
      value: run.run_end_ts_utc ? formatRunTimestamp(run.run_end_ts_utc) : null,
      title: runTimestampTitle(run.run_end_ts_utc),
    },
    { label: 'Duration', value: runDuration(run), title: undefined },
  ].filter((entry): entry is { label: string; value: string; title: string | undefined } =>
    entry.value !== null
  );

  return (
    <PageHeader
      // 30/600, and never mono: a run name is a name, and setting it in the code face
      // makes every run read as an identifier rather than as the thing it identifies.
      title={run.name}
      titleProps={{
        'data-testid': 'run-detail-title',
        className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]',
      }}
      titleAside={<StatusBadge status={run.status} className="text-xs" />}
      actions={
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <Button
            size="sm"
            className="max-sm:flex-1"
            onClick={() => {
              const params = new URLSearchParams();
              params.set('runs', String(run.id));
              router.push(`/analytics/compare?${params.toString()}`);
            }}
            data-testid="compare-run-button"
          >
            <IconArrowsLeftRight aria-hidden="true" />
            Compare
          </Button>
          <ExportBundleDialog run={run} workspaceRole={workspaceRole} />
          <RunActionsMenu
            run={run}
            onRunUpdated={onRunUpdated}
            onArchived={onArchived}
            workspaceRole={workspaceRole}
          />
        </div>
      }
    >
      {facts.length > 0 && (
        <div
          className="mt-[7px] flex min-w-0 flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground"
          data-testid="run-detail-facts"
        >
          {facts.map((fact, index) => (
            <span key={fact.key} className="flex items-baseline gap-x-2">
              {index > 0 && (
                <span aria-hidden="true" className="text-muted-foreground/55">
                  ·
                </span>
              )}
              <span className={cn(fact.mono && 'font-mono', fact.className)} data-testid={fact.testId}>
                {fact.node}
              </span>
            </span>
          ))}
        </div>
      )}
      {meta.length > 0 && (
        <dl
          className="mt-[13px] flex min-w-0 flex-wrap gap-x-[26px] gap-y-2.5"
          data-testid="run-detail-meta"
        >
          {meta.map((entry) => (
            <div key={entry.label}>
              <dt className="text-xs text-muted-foreground">{entry.label}</dt>
              <dd className="mt-px font-mono text-[13px] tabular-nums" title={entry.title}>
                {entry.value}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </PageHeader>
  );
}
