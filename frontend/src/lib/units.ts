// Display-only normalisation of raw CSV unit symbols, limited to the degree sign and the
// ASCII `*`: a canonical form for `mmol/L/hr` would state a unit the file never claimed.
const TEMPERATURE_SYMBOLS: Readonly<Record<string, string>> = {
  C: '°C',
  c: '°C',
  degC: '°C',
  'deg C': '°C',
  celsius: '°C',
  Celsius: '°C',
  F: '°F',
  degF: '°F',
  'deg F': '°F',
};

/** An em dash, not the `--` for missing data: a dimensionless metric is a known answer, not a gap. */
export const DIMENSIONLESS_SYMBOL = '—';

export function formatUnitSymbol(symbol: string | null | undefined): string | null {
  const trimmed = symbol?.trim();
  if (!trimmed) return null;

  const temperature = TEMPERATURE_SYMBOLS[trimmed];
  if (temperature) return temperature;

  return trimmed.replaceAll('*', '·');
}

export function formatRawUnitSymbols(symbols: readonly string[]): string | null {
  const formatted = symbols
    .map((symbol) => formatUnitSymbol(symbol))
    .filter((symbol): symbol is string => symbol !== null);
  return formatted.length > 0 ? [...new Set(formatted)].join(', ') : null;
}

/** `( RPM )` and `RPM` match, and so do `um` and `uM`: a CSV header's case differs from the mapping's. */
function sameUnit(a: string, b: string): boolean {
  const normalise = (value: string) => value.toLowerCase().replaceAll(/\s+/gu, '');
  return normalise(a) === normalise(b);
}

/**
 * A metric's name with its unit appended once. CSV-derived names often already end in the
 * unit, and appending unconditionally gave `Agitation (RPM) (RPM)` (#537). Only the metric's
 * own unit is shed: `Feed A (bolus)` keeps its qualifier.
 */
export function formatMetricLabel(
  displayName: string,
  units: string | readonly string[] | null | undefined
): string {
  const name = displayName.trim();
  const symbols = (typeof units === 'string' ? [units] : (units ?? []))
    .map((symbol) => symbol?.trim())
    .filter((symbol): symbol is string => Boolean(symbol));
  if (symbols.length === 0) return name;

  const suffix = symbols.join(', ');
  const trailing = /^(.*?)\s*\(([^()]*)\)$/u.exec(name);
  const parenthesised = trailing?.[2];
  // A name that is only its unit, `(RPM)`, has no head to keep and stays whole.
  const head = trailing?.[1]?.trim();
  const isOwnUnit =
    parenthesised !== undefined &&
    Boolean(head) &&
    (sameUnit(parenthesised, suffix) || symbols.some((symbol) => sameUnit(parenthesised, symbol)));

  return `${isOwnUnit && head ? head : name} (${suffix})`;
}

// Only an exact trailing unit is dropped, compared after `formatUnitSymbol` so `(C)` and
// `°C` match; `Optical Density (600nm)` keeps its parenthesis.
export function metricNameWithoutUnit(name: string, unit: string | null): string {
  const symbol = formatUnitSymbol(unit);
  if (!symbol) return name;
  const trailing = /^(.*?)\s*\(([^()]*)\)\s*$/.exec(name);
  if (!trailing) return name;
  if (formatUnitSymbol(trailing[2]) !== symbol) return name;
  // A name that is only its unit strips to the empty string; the raw name at least identifies the curve.
  return trailing[1] || name;
}
