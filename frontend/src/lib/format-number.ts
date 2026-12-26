const DEFAULT_LOCALE = 'en-GB';
const DEFAULT_COUNT = new Intl.NumberFormat(DEFAULT_LOCALE);
const BYTE_UNITS = ['KiB', 'MiB', 'GiB'] as const;

export function formatCount(value: number, locale: string = DEFAULT_LOCALE): string {
  const formatter = locale === DEFAULT_LOCALE ? DEFAULT_COUNT : new Intl.NumberFormat(locale);
  return formatter.format(value === 0 ? 0 : value);
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${formatCount(bytes)} B`;
  let value = bytes / 1024;
  let unit = 0;
  while (Math.round(value) >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const tenths = Math.round(value * 10) / 10;
  const shown = tenths < 10 ? tenths.toFixed(1) : formatCount(Math.round(value));
  return `${shown} ${BYTE_UNITS[unit]}`;
}
