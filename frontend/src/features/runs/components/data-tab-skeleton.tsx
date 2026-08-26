'use client';

import { PANEL_GRID_CLASS } from '@/features/runs/components/metric-panel-grid';
import { MetricPanelSkeleton } from '@/features/runs/components/metric-panel-skeleton';
import { DEFAULT_FALLBACK_PANELS } from '@/features/runs/lib/metric-presets';

function Block({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <span className={`block rounded bg-muted ${className ?? ''}`} style={style} />;
}

/**
 * The Data tab's shape, before its data.
 *
 * It reuses the grid's own class — same columns, same gap — and the panel's own skeleton,
 * so the columns a run will land in are the columns it is loading in. A skeleton with its
 * own layout is a second layout to keep in step, and it is wrong on the one width nobody
 * tested it at.
 */
export function DataTabSkeleton() {
  return (
    <div aria-hidden="true" className="space-y-3" data-testid="data-tab-skeleton">
      <div className="flex flex-wrap items-center gap-1.5">
        {[132, 118, 86, 104].map((width) => (
          <Block key={width} className="h-[26px]" style={{ width }} />
        ))}
        <Block className="h-[26px] w-[92px] opacity-60" />
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Block className="h-[30px] w-[322px] rounded-md" />
        <Block className="h-4 w-[150px]" />
        <span className="flex-1" />
        <Block className="h-[30px] w-[170px] rounded-md" />
      </div>
      <div className="@container">
        <div className={PANEL_GRID_CLASS}>
          {Array.from({ length: DEFAULT_FALLBACK_PANELS }, (_, index) => (
            <MetricPanelSkeleton key={index} />
          ))}
        </div>
      </div>
    </div>
  );
}
