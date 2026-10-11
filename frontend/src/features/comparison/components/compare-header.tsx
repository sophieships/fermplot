'use client';

import { IconChevronDown, IconDownload } from '@tabler/icons-react';
import type * as React from 'react';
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
  saveEvidence,
}: CompareHeaderProps) {
  return (
    <PageHeader
      className="mb-4"
      title="Compare"
      titleProps={{ className: 'text-[30px] leading-none font-semibold tracking-[-0.015em]' }}
      actions={
        runCount > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" disabled={exportDisabled} onClick={onShare}>
              Copy link
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="secondary" disabled={exportDisabled}>
                  <IconDownload aria-hidden="true" />
                  Export
                  <IconChevronDown aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={onExportBundle}>
                  CSV, one column per run and metric
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={onExportLongCsv}>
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
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs">
          <Fact
            label="Metrics"
            // Falls back to the plotted count while the catalog request is in flight, never "of 0".
            value={`${plottedMetricCount} of ${availableMetricCount || plottedMetricCount}`}
          />
          <Fact
            label="Window"
            value={xDomain ? alignmentWindowLabel(alignment, xDomain) : '—'}
            testId="compare-window"
          />
        </dl>
      )}
    </PageHeader>
  );
}

function Fact({ label, value, testId }: { label: string; value: string; testId?: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-mono tabular-nums" data-testid={testId}>
        {value}
      </dd>
    </div>
  );
}
