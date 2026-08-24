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

/**
 * Compare two unit-ish strings the way a reader would: `( RPM )` and `RPM` are the same
 * symbol, and so are `mmol/L*hr` and `mmol / L*hr`. Case is folded because a CSV header
 * writes `um` where the mapping stores `uM`.
 */
function sameUnit(a: string, b: string): boolean {
  const normalise = (value: string) => value.toLowerCase().replaceAll(/\s+/gu, '');
  return normalise(a) === normalise(b);
}

/**
 * A metric's name with its unit appended exactly once.
 *
 * Column names are CSV-derived, so a great many of them already end in the unit the
 * header wrote between parentheses -- `Agitation (RPM)`, `Cell Diameter (um)`. Appending
 * the mapped unit unconditionally produced `Agitation (RPM) (RPM)` in the run-detail
 * legend, the compare metric chips and the compare grid subtitles (#537).
 *
 * So a trailing parenthesised group is dropped first, but only when it *is* this metric's
 * own unit: `Feed A (bolus)` keeps its qualifier, and `Off-gas CO2 (%)` reported in `g/L`
 * keeps both, because the name's parenthetical is then saying something the unit does not.
 *
 * `units` takes the array form the comparison API returns; several units are joined the
 * way the endpoint's own label did, and a name ending in any one of them still sheds it.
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
  // A name that is *only* its unit -- `(RPM)` -- has no head left to keep, so it stays whole
  // rather than being reduced to a bare unit twice over.
  const head = trailing?.[1]?.trim();
  const isOwnUnit =
    parenthesised !== undefined &&
    Boolean(head) &&
    (sameUnit(parenthesised, suffix) || symbols.some((symbol) => sameUnit(parenthesised, symbol)));

  return `${isOwnUnit && head ? head : name} (${suffix})`;
}
