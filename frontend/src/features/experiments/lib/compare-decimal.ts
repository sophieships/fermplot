function parseDecimal(text: string) {
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(text.trim());
  if (!match) throw new Error(`Not a decimal: ${text}`);
  const fraction = match[3] ?? match[4] ?? '';
  const written = `${match[2] ?? ''}${fraction}`;
  const digits = written.replace(/^0+/, '');
  if (!digits) return { sign: 0, digits, power: BigInt(0) };
  return {
    sign: match[1] === '-' ? -1 : 1,
    digits,
    power: BigInt(digits.length - fraction.length) + BigInt(match[5] ?? 0),
  };
}

/** Exact decimal order. A typed exponent can be too large to scale both sides to one integer. */
export function compareDecimal(a: string, b: string): number {
  const left = parseDecimal(a);
  const right = parseDecimal(b);
  if (left.sign !== right.sign) return left.sign < right.sign ? -1 : 1;
  if (left.power !== right.power) return left.power < right.power ? -left.sign : left.sign;
  const width = Math.max(left.digits.length, right.digits.length);
  const [first, second] = [left, right].map(({ digits }) => digits.padEnd(width, '0'));
  if (first === second) return 0;
  return first < second ? -left.sign : left.sign;
}
