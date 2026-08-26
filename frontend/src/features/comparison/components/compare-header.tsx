'use client';

import { IconDownload, IconPlus } from '@tabler/icons-react';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { alignmentWindowLabel, type CompareAlignment } from '../lib/compare-alignment';

interface CompareHeaderProps {
  runCount: number;
  plottedMetricCount: number;
  availableMetricCount: number;
  /** The shared x span, or null before anything has been plotted. */
  xDomain: readonly [number, number] | null;
  /** Which decides whether the window is a duration or two dates. */
  alignment: CompareAlignment;
  onAddRuns: () => void;
  onExportBundle: () => void;
  exportDisabled: boolean;
}

/**
 * Title, the three facts that frame a cohort, and the screen's two actions.
 *
 * Add runs is primary and Export bundle secondary at every width — Compare has no campaign
 * action, so the reserved `--cta` orange stays unspent here and the only orange on the
 * screen is the event bands. The fact row is Runs · Metrics · Window because those are the
 * three numbers that change what every panel below means.
 */
export function CompareHeader({
  runCount,
  plottedMetricCount,
  availableMetricCount,
  xDomain,
  alignment,
  onAddRuns,
  onExportBundle,
  exportDisabled,
}: CompareHeaderProps) {
  return (
    <PageHeader
      className="mb-4"
      title="Compare"
      titleProps={{ className: 'text-[30px] leading-none font-semibold tracking-[-0.015em]' }}
      actions={
        // Hidden at 375, where the cohort row already carries Add beside the sheet
        // trigger: two primary buttons saying the same thing, one above the other, is the
        // reader deciding between them before they have seen a panel.
        <div className="flex flex-wrap items-center gap-2 max-sm:hidden">
          <Button onClick={onAddRuns} data-testid="header-add-runs">
            <IconPlus aria-hidden="true" />
            Add runs
          </Button>
          <Button variant="secondary" disabled={exportDisabled} onClick={onExportBundle}>
            <IconDownload aria-hidden="true" />
            Export bundle
          </Button>
        </div>
      }
    >
      <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs">
        <Fact label="Runs" value={`${runCount} of ${MAX_COMPARISON_RUNS}`} />
        <Fact
          label="Metrics"
          // The denominator is the catalog's, and falls back to the plotted count while
          // that request is still in flight — never a "of 0" the reader has to unlearn.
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
