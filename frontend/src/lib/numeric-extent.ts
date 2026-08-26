/**
 * The `[min, max]` of a numeric list, without spreading it onto the stack.
 *
 * `Math.min(...times)` is the idiomatic one-liner and it is a crash waiting for a big run.
 * The spread passes every element as an *argument*, and every engine caps how many
 * arguments a call may carry -- V8 throws `RangeError: Maximum call stack size exceeded`
 * somewhere around 125k. A run's `unified_time` is the union of every variable's
 * timestamps, so a long fermentation logged at ten-second resolution clears that on its
 * own, and the throw happens above the per-panel error boundary: the whole Data tab goes,
 * not one panel, and it goes for exactly the runs with the most data in them.
 *
 * A single pass costs one comparison per element and cannot throw. Returns null for an
 * empty list, because there is no honest extent of nothing -- callers turn that into "this
 * run has no plottable point" rather than into `[Infinity, -Infinity]`.
 */
export function numericExtent(values: readonly number[]): [number, number] | null {
  if (values.length === 0) return null;
  let min = values[0];
  let max = values[0];
  for (let index = 1; index < values.length; index += 1) {
    const value = values[index];
    if (value < min) min = value;
    else if (value > max) max = value;
  }
  return [min, max];
}
