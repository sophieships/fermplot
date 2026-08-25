/**
 * The chart contract every fermPlot figure is built to (#565).
 *
 * A process chart is evidence, not decoration: what it draws has to be what the
 * instrument recorded. These rules are the ones that were being broken, so they
 * live in one place and every option builder spreads them in rather than
 * restating them.
 *
 * 1. **No smoothing, no animation, no connecting across nulls.** A monotone
 *    cubic through measured -- and decimated -- samples invents readings between
 *    them; an ease-in animation shows values the run never had while it runs;
 *    joining across a null draws a line through a gap the data does not fill.
 *    `smooth: false`, `animation: false`, `connectNulls: false`, everywhere,
 *    including the publication export and the dashboard bar chart.
 * 2. **Never clip data.** Every value axis is `scale: true`: the extent is the
 *    data's, not a zero anchor ECharts nices away from it. A shared extent
 *    across small multiples is fine while it still contains every sample.
 * 3. **Unit-driven precision.** Every tooltip and every table cell of a plotted
 *    value goes through `formatMeasurement` (`lib/format-measurement.ts`), so a
 *    number on a chart carries its unit and no more digits than it has.
 * 4. **Colour by slot order within one chart, stable while shown.** The first
 *    plotted series takes `--chart-1`. A run keeps its slot for as long as it is
 *    on screen, and a slot is never derived from a global identity.
 * 5. **Tokens, not hex.** Colours come from `lib/chart-theme.ts`, which reads
 *    the design tokens; builders are pure functions of `(data, ChartTheme)`.
 * 6. **Events are markers.** Run events are `--event` markLines and nothing else
 *    on a chart is that orange.
 * 7. **Decimation is visible.** A downsampled response says so above the chart.
 */

/** Rule 1, for a chart option. Spread at the top level of every option. */
export const CHART_ANIMATION = false;

/**
 * Rule 1, for a series.
 *
 * Spread rather than exported as constants so a new series type cannot pick up
 * one half of the rule and miss the other.
 */
export function baseSeries(): { smooth: false; connectNulls: false } {
  return { smooth: false, connectNulls: false };
}

/**
 * Rule 2, for a value axis.
 *
 * `scale: true` is the whole of it: ECharts otherwise stretches a value axis to
 * include zero, which flattens a curve that lives in a narrow band far from it
 * (pH 6.8-7.2, a temperature in °C) into a straight line across the top of the
 * plot. An explicit `min`/`max` still overrides this, which is how the
 * comparison small multiples share one extent -- see rule 2 on why that is
 * allowed.
 */
export function baseValueAxis(): { type: 'value'; scale: true } {
  return { type: 'value', scale: true };
}
