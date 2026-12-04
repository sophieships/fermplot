'use client';

import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';

function Block({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <span className={`block rounded bg-muted ${className ?? ''}`} style={style} />;
}

// The real panel's height, from the panel's constant: nothing may move when the response lands.
export function MetricPanelSkeleton() {
  return (
    <section
      aria-hidden="true"
      className="rounded-lg border bg-card px-3 py-2.5"
      data-testid="metric-panel-skeleton"
    >
      <header className="flex h-6 items-center gap-1.5">
        <Block className="h-[3px] w-3" />
        <Block className="h-[11px] w-[118px]" />
        <Block className="h-[9px] w-11" />
      </header>
      <div className="mt-1 flex gap-2" style={{ height: PANEL_CHART_HEIGHT_PX }}>
        <div className="flex w-6 flex-col justify-between pb-5">
          {[0, 1, 2, 3].map((tick) => (
            <Block key={tick} className="h-[9px] w-5" />
          ))}
        </div>
        {/* eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160) */}
        <Block className="mb-5 flex-1 rounded-md opacity-[0.62]" />
      </div>
      <div className="mt-1.5 h-4">
        <Block className="h-[9px] w-[172px]" />
      </div>
    </section>
  );
}
