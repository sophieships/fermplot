import { IconArrowsLeftRight } from '@tabler/icons-react';
import { useNavigate } from '@tanstack/react-router';
import type * as React from 'react';
import { DownloadExcel } from '@/components/download-excel';
import { PageHeader } from '@/components/page-header';
import { StatusBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ReferenceRuns } from '@/features/reference-runs';
import { ExperimentLink } from '@/features/runs/components/experiment-link';
import { ExportBundleDialog } from '@/features/runs/components/export-bundle-dialog';
import { RunActionsMenu } from '@/features/runs/components/run-actions-menu';
import { corpusValue } from '@/features/runs/lib/run-corpus';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { RunStatus } from '@/lib/run-status';
import { DAYS_FROM_HOURS, formatDuration } from '@/lib/run-utils';
import { cn } from '@/lib/utils';
import { RunSetupButton } from './run-setup-button';
import { VesselSheetsButton } from './vessel-sheets-button';

interface RunHeaderProps {
  run: RunDetail;
  workspaceRole: string | undefined;
  onArchived: () => void;
}

function headerDuration(hours: number): string {
  return hours >= DAYS_FROM_HOURS
    ? `${formatDuration(hours)} · ${hours.toFixed(0)} h`
    : formatDuration(hours);
}

interface RunFact {
  key: string;
  node: React.ReactNode;
  mono?: boolean;
  className?: string;
  testId?: string;
}

function runFacts(run: RunDetail): RunFact[] {
  const metadata = run.metadata;
  const scale = corpusValue(metadata, 'scale_l');
  const candidates: (RunFact | null)[] = [
    run.experiment_id
      ? {
          key: 'experiment',
          node: <ExperimentLink experimentId={run.experiment_id} />,
          // An experiment name is hyphen-free, so without this it widens the fact row past the page.
          className: 'min-w-0 max-w-full break-words [overflow-wrap:anywhere]',
          testId: 'run-detail-experiment-summary',
        }
      : null,
    run.experiment_id && metadata?.planned_metrics
      ? {
          key: 'design',
          node: 'Experiment factors take precedence over setup targets in analysis.',
        }
      : null,
    { key: 'program', node: corpusValue(metadata, 'program'), mono: true },
    { key: 'site', node: corpusValue(metadata, 'site') },
    scale ? { key: 'scale', node: `${scale} L`, mono: true } : null,
    run.organism
      ? {
          key: 'organism',
          node: (
            <>
              <i>{run.organism.scientific_name}</i>
              {run.strain ? ` ${run.strain}` : null}
            </>
          ),
        }
      : null,
  ];
  return candidates.filter((fact): fact is RunFact => fact !== null && fact.node !== null);
}

export function RunHeader({ run, workspaceRole, onArchived }: RunHeaderProps) {
  const navigate = useNavigate();
  const facts = runFacts(run);
  const meta = [
    {
      label: 'Started',
      value: run.run_start_ts_utc ? formatTimestamp(run.run_start_ts_utc) : null,
      title: timestampTitle(run.run_start_ts_utc),
    },
    {
      label: 'Ended',
      value: run.run_end_ts_utc ? formatTimestamp(run.run_end_ts_utc) : null,
      title: timestampTitle(run.run_end_ts_utc),
    },
    {
      label: 'Duration',
      value: run.duration_hours == null ? null : headerDuration(run.duration_hours),
      title: undefined,
    },
  ].filter(
    (entry): entry is { label: string; value: string; title: string | undefined } =>
      entry.value !== null
  );

  return (
    <PageHeader
      title={run.name}
      titleProps={{
        'data-testid': 'run-detail-title',
        className: 'text-[1.875rem] leading-[1.1] tracking-[-0.015em]',
      }}
      titleAside={<StatusBadge status={run.status} />}
      actions={
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <Button
            size="sm"
            className="max-sm:flex-1"
            onClick={() =>
              void navigate({ to: '/analytics/compare', search: { runs: String(run.id) } })
            }
            data-testid="compare-run-button"
          >
            <IconArrowsLeftRight aria-hidden="true" />
            Compare
          </Button>
          <RunSetupButton runId={run.id} />
          {run.status !== RunStatus.ARCHIVED && <ReferenceRuns runs={[run]} />}
          <VesselSheetsButton ids={[run.id]} />
          <DownloadExcel selection={[run.id]} />
          <ExportBundleDialog run={run} workspaceRole={workspaceRole} />
          <RunActionsMenu run={run} onArchived={onArchived} workspaceRole={workspaceRole} />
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
              <span
                className={cn(fact.mono && 'font-mono', fact.className)}
                data-testid={fact.testId}
              >
                {fact.node}
              </span>
            </span>
          ))}
        </div>
      )}
      {meta.length > 0 && (
        <dl
          className="mt-[13px] flex min-w-0 flex-wrap gap-x-6.5 gap-y-2.5"
          data-testid="run-detail-meta"
        >
          {meta.map((entry) => (
            <div key={entry.label}>
              <dt className="text-xs text-muted-foreground">{entry.label}</dt>
              <dd className="mt-px font-mono text-mono tabular-nums" title={entry.title}>
                {entry.value}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </PageHeader>
  );
}
