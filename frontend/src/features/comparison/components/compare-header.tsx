import { IconChevronDown, IconDownload } from '@tabler/icons-react';
import type * as React from 'react';
import { Fact } from '@/components/fact';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { ReferenceRuns } from '@/features/reference-runs';
import { alignmentWindowLabel, type CompareAlignment } from '../lib/compare-alignment';
import type { CohortRun } from './cohort-strip';

interface CompareHeaderProps {
  runs: readonly CohortRun[];
  plottedMetricCount: number;
  availableMetricCount: number;
  xDomain: readonly [number, number] | null;
  alignment: CompareAlignment;
  onExportBundle: () => void;
  onExportLongCsv: () => void;
  onExportSummaryCsv?: () => void;
  onShare: () => void;
  exportDisabled: boolean;
  saveEvidence?: React.ReactNode;
}

export function CompareHeader({
  runs,
  plottedMetricCount,
  availableMetricCount,
  xDomain,
  alignment,
  onExportBundle,
  onExportLongCsv,
  onExportSummaryCsv,
  onShare,
  exportDisabled,
  saveEvidence,
}: CompareHeaderProps) {
  return (
    <PageHeader
      className="mb-4"
      title="Compare"
      titleProps={{ className: 'text-[30px] leading-none font-semibold tracking-[-0.015em]' }}
      actions={
        runs.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 sm:justify-end">
            <Button variant="secondary" disabled={exportDisabled} onClick={onShare}>
              Copy link
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="secondary" disabled={exportDisabled && !onExportSummaryCsv}>
                  <IconDownload aria-hidden="true" />
                  Export
                  <IconChevronDown aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem disabled={exportDisabled} onSelect={onExportBundle}>
                  {onExportSummaryCsv
                    ? 'CSV, treatment readings'
                    : 'CSV, one column per run and metric'}
                </DropdownMenuItem>
                {onExportSummaryCsv ? (
                  <DropdownMenuItem onSelect={onExportSummaryCsv}>
                    CSV, treatment summary
                  </DropdownMenuItem>
                ) : (
                  <DropdownMenuItem onSelect={onExportLongCsv}>
                    CSV, one row per reading
                  </DropdownMenuItem>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
            <ReferenceRuns runs={runs} />
            {saveEvidence}
          </div>
        )
      }
    >
      {runs.length > 0 && (
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1">
          <Fact label="Metrics" numeric>
            {/* Falls back to the plotted count while the catalog request is in flight, never "of 0". */}
            {`${plottedMetricCount} of ${availableMetricCount || plottedMetricCount}`}
          </Fact>
          <Fact label="Window" numeric testId="compare-window">
            {xDomain ? alignmentWindowLabel(alignment, xDomain) : '—'}
          </Fact>
        </dl>
      )}
    </PageHeader>
  );
}
