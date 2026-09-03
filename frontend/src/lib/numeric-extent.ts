/**
 * `[min, max]` in one pass, or null for an empty list. Not `Math.min(...values)`: the spread
 * passes every element as an argument and V8 throws `RangeError` around 125k, which a run's
 * `unified_time` clears.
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
