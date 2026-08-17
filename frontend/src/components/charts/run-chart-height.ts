/**
 * Height of the run time-series canvas, as a Tailwind class pair.
 *
 * 300px below `md`: 450 is over half of a 390x844 phone, which leaves the tab
 * strip and the plot builder above the chart fighting for the rest.
 *
 * A class pair rather than a measured breakpoint, because `useIsMobile` only
 * reports after the first paint -- a phone painted one 450px frame and then
 * dropped to 300, which is the jump the data tab's skeletons exist to avoid. CSS
 * is right on the first frame, and it costs no zoom either: `echarts-for-react`
 * binds `size-sensor` to the element (`echarts-for-react/lib/core.js:99`), so a
 * rotation across the breakpoint is answered with `resize()` and never rebuilds
 * the option.
 *
 * Its own module because the chart module imports ECharts, and a value import
 * from there would put 219 kB of it back in the `/runs/[id]` page chunk -- the
 * same reason `features/runs/components/data-tab.tsx` imports the chart
 * dynamically. Shared so the skeletons that stand in for this box cannot drift
 * from it.
 */
export const RUN_CHART_HEIGHT_CLASS = 'h-[300px] md:h-[450px]';
