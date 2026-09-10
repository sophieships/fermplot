'use client';

import { IconDownload, IconPlus } from '@tabler/icons-react';
import type * as React from 'react';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { alignmentWindowLabel, type CompareAlignment } from '../lib/compare-alignment';

interface CompareHeaderProps {
  runCount: number;
  plottedMetricCount: number;
  availableMetricCount: number;
  xDomain: readonly [number, number] | null;
  alignment: CompareAlignment;
  onAddRuns: () => void;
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
  onAddRuns,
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
        <div className="flex flex-wrap items-center gap-2">
          <Button className="max-sm:hidden" onClick={onAddRuns} data-testid="header-add-runs">
            <IconPlus aria-hidden="true" />
            Add runs
          </Button>
          <Button variant="secondary" disabled={exportDisabled} onClick={onShare}>Copy link</Button>
          <Button variant="secondary" disabled={exportDisabled} onClick={onExportBundle}>
            <IconDownload aria-hidden="true" />
            Export bundle
          </Button>
          <Button variant="secondary" disabled={exportDisabled} onClick={onExportLongCsv}
            title="One row per retained reading, with run, metric, unit and quality">
            <IconDownload aria-hidden="true" />
            CSV (long)
          </Button>
          {saveEvidence}
        </div>
      }
    >
      <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs">
        <Fact label="Runs" value={`${runCount} of ${MAX_COMPARISON_RUNS}`} />
        <Fact
          label="Metrics"
          // Falls back to the plotted count while the catalog request is in flight, never "of 0".
          value={`${plottedMetricCount} of ${availableMetricCount || plottedMetricCount}`}
        />
        <Fact label="Window" value={xDomain ? alignmentWindowLabel(alignment, xDomain) : '—'} />
      </dl>
    </PageHeader>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-mono tabular-nums">{value}</dd>
    </div>
  );
}
