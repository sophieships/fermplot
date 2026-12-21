export type LevelOrder = number | string;

export function compareLevelOrder(left: LevelOrder, right: LevelOrder): number {
  if (typeof left === 'number' && typeof right === 'number') return left - right;
  return String(left).localeCompare(String(right), undefined, { numeric: true });
}

// Decimal strings retain authored precision; only equivalent spellings share a level.
export function decimalKey(value: string): string {
  const [mantissa, exponent = '0'] = value.toLowerCase().split('e');
  const negative = mantissa.startsWith('-');
  const unsigned = mantissa.replace(/^[+-]/, '');
  const [integer, fraction = ''] = unsigned.split('.');
  let digits = `${integer}${fraction}`.replace(/^0+/, '');
  if (!digits) return '0';
  let power = Number(exponent) - fraction.length;
  while (digits.endsWith('0')) {
    digits = digits.slice(0, -1);
    power += 1;
  }
  return `${negative ? '-' : ''}${digits}e${power}`;
}
