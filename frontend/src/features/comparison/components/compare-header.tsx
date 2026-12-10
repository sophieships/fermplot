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
import { alignmentWindowLabel, type CompareAlignment } from '../lib/compare-alignment';

interface CompareHeaderProps {
  runCount: number;
  plottedMetricCount: number;
  availableMetricCount: number;
  xDomain: readonly [number, number] | null;
  alignment: CompareAlignment;
  onExportBundle: () => void;
  onExportLongCsv: () => void;
  onShare: () => void;
  exportDisabled: boolean;
  csvDisabled: boolean;
  saveEvidence?: React.ReactNode;
}

export function CompareHeader({
  runCount,
  plottedMetricCount,
  availableMetricCount,
  xDomain,
  alignment,
  onExportBundle,
  onExportLongCsv,
  onShare,
  exportDisabled,
  csvDisabled,
  saveEvidence,
}: CompareHeaderProps) {
  return (
    <PageHeader
      className="mb-4"
      title="Compare"
      titleProps={{ className: 'text-[30px] leading-none font-semibold tracking-[-0.015em]' }}
      actions={
        runCount > 0 && (
          <div className="flex flex-wrap items-center gap-2 sm:justify-end">
            <Button variant="secondary" disabled={exportDisabled} onClick={onShare}>
              Copy link
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="secondary" disabled={exportDisabled || csvDisabled}>
                  <IconDownload aria-hidden="true" />
                  Export
                  <IconChevronDown aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem disabled={csvDisabled} onSelect={onExportBundle}>
                  CSV, one column per run and metric
                </DropdownMenuItem>
                <DropdownMenuItem disabled={csvDisabled} onSelect={onExportLongCsv}>
                  CSV, one row per reading
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            {saveEvidence}
          </div>
        )
      }
    >
      {runCount > 0 && (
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
