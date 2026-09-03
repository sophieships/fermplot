/**
 * Run chart canvas height. Its own module: a value import from the chart module would
 * put ECharts back in the `/runs/[id]` page chunk. A class pair, not `useIsMobile`,
 * which reports after the first paint and painted a 450px frame before dropping to 300.
 */
export const RUN_CHART_HEIGHT_CLASS = 'h-[300px] md:h-[450px]';
