/**
 * Display formatting for unit symbols.
 *
 * Units are not seeded from a catalog: they are created during ingestion from whatever
 * the CSV header said between the parentheses, so `°C` arrives as `C`, `mmol/(L·h)` as
 * `mmol/L*hr`, and two columns for the same physical quantity can disagree. There is no
 * source data to fix — the raw symbol is what the file carried, and rewriting the stored
 * value would be rewriting the upload.
 *
 * So this normalises for *display* only, and conservatively: the degree sign, which a
 * keyboard cannot easily produce and no one means to omit, and the ASCII `*` that stands
 * for a multiplication dot. Everything else is shown exactly as uploaded — inventing a
 * canonical form for `mmol/L/hr` risks stating a unit the file never claimed.
 */

/** Bare temperature letters, as they arrive from a CSV header. */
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

/**
 * What a unit-less value is shown as.
 *
 * An em dash, not the "--" used for missing data: a dimensionless metric — pH, an optical
 * density, a ratio — has no unit by nature, and rendering that identically to "we do not
 * know" made the two indistinguishable in the mappings table.
 */
export const DIMENSIONLESS_SYMBOL = '—';

/** The label a reader gets on hovering or focusing a dimensionless value. */
export const DIMENSIONLESS_LABEL = 'Dimensionless — this metric carries no unit';

export function formatUnitSymbol(symbol: string | null | undefined): string | null {
  const trimmed = symbol?.trim();
  if (!trimmed) return null;

  const temperature = TEMPERATURE_SYMBOLS[trimmed];
  if (temperature) return temperature;

  // `g*h` and `mmol/L*hr` mean a product; the dot is the typographic form of it.
  return trimmed.replaceAll('*', '·');
}

/** Every distinct raw symbol a source column carried, formatted and de-duplicated. */
export function formatRawUnitSymbols(symbols: readonly string[]): string | null {
  const formatted = symbols
    .map((symbol) => formatUnitSymbol(symbol))
    .filter((symbol): symbol is string => symbol !== null);
  return formatted.length > 0 ? [...new Set(formatted)].join(', ') : null;
}
