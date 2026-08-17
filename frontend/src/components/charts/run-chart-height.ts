/**
 * Height of the run time-series canvas, as a Tailwind class pair.
 *
 * 300px below `md`: 450 is over half of a 390x844 phone, which leaves the tab
 * strip and the plot builder above the chart fighting for the rest.
 *
 * A class pair rather than a measured breakpoint, because `useIsMobile` only
 * reports after the first paint -- a phone painted one 450px frame and then
 * dropped to 300, which is the jump the data tab's skeletons exist to avoid.
 *
 * The height also stops being something ECharts has to rebuild for:
 * `echarts-for-react` binds `size-sensor` to the element
 * (`echarts-for-react/lib/core.js:99`), so the class change arrives as
 * `resize()`. That is not a promise about rotation -- a rotation changes the
 * measured width too, and a multi-axis run rebuilds its option on a width step
 * and loses its zoom exactly as it did before this class existed
 * (`run-time-series-chart.tsx` `WIDTH_STEP_PX`). Only a single-axis run, which
 * never measures, is resize-only end to end.
 *
 * Its own module because the chart module imports ECharts, and a value import
 * from there would put 219 kB of it back in the `/runs/[id]` page chunk -- the
 * same reason `features/runs/components/data-tab.tsx` imports the chart
 * dynamically. Shared so the skeletons that stand in for this box cannot drift
 * from it.
 */
export const RUN_CHART_HEIGHT_CLASS = 'h-[300px] md:h-[450px]';
