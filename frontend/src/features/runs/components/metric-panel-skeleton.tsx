'use client';

import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';

/** A grey block. `--muted`, r 4, and deliberately no pulse. */
function Block({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <span className={`block rounded bg-muted ${className ?? ''}`} style={style} />;
}

/**
 * The panel's own shape, before its data.
 *
 * Same card, same 24px header, same chart box, same footnote line — so nothing on the page
 * moves when the response lands. That is the whole point of it, and it is why the height
 * comes from the panel's constant rather than from a number typed twice.
 *
 * Static, no pulse: a grid of eight pulsing rectangles is a page that looks broken, and
 * the loading state is the one a slow run is looked at for longest.
 */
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
        {/* The plot block sits back from the tick labels, so the skeleton reads as a chart
            rather than as one solid rectangle. */}
        <Block className="mb-5 flex-1 rounded-md opacity-[0.62]" />
      </div>
      <div className="mt-1.5 h-4">
        <Block className="h-[9px] w-[172px]" />
      </div>
    </section>
  );
}
