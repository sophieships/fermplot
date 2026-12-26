import type { PrintedComparison } from '@/lib/format-measurement';

type Bound = number | string | null | undefined;
type Limit = { lower?: Bound; upper?: Bound };

const DECIMAL = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;

export function isDecimalText(text: string): boolean {
  return DECIMAL.test(text.trim());
}

function parseDecimal(text: string) {
  const match = DECIMAL.exec(text.trim());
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

/** Order two stored values by their distance from a declared decimal, as rankings do. */
export function compareDistance(a: number, b: number, target: string): number {
  const decimals = [String(a), String(b), target].map(parseDecimal);
  const places = decimals.map(({ digits, power }) => power - BigInt(digits.length));
  const least = places.reduce((left, right) => (left < right ? left : right));
  const [left, right, center] = decimals.map(
    ({ sign, digits }, i) => BigInt(sign) * BigInt(digits || 0) * BigInt(10) ** (places[i] - least)
  );
  const [near, far] = [left, right].map((value) =>
    value < center ? center - value : value - center
  );
  if (near === far) return 0;
  return near < far ? -1 : 1;
}

/**
 * Declared limits print in full, so only `values` can gain figures. A limit can be decimal text
 * with more figures than a number holds.
 */
export function limitComparisons(
  values: readonly (number | null | undefined)[],
  limit: Limit | null | undefined
): PrintedComparison[] {
  return [limit?.lower, limit?.upper].flatMap((bound) =>
    bound == null
      ? []
      : values
          .filter((value) => value != null)
          .map((value) => ({
            values: [value],
            compare: (printed: number) => compareDecimal(String(printed), String(bound)),
          }))
  );
}
