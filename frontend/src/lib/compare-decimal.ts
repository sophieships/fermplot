import type { PrintedComparison } from '@/lib/format-measurement';

type Bound = number | string | null | undefined;
type Limit = { lower?: Bound; upper?: Bound };

const DECIMAL = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;

function decimalParts(match: RegExpExecArray) {
  const fraction = match[3] ?? match[4] ?? '';
  return {
    digits: ((match[2] ?? '') + fraction).replace(/^0+/, ''),
    exponent: BigInt(match[5] ?? 0) - BigInt(fraction.length),
  };
}

// Unicode decimal digits occupy blocks of ten, sometimes with consecutive blocks.
function asciiDigit(character: string): string {
  const code = character.codePointAt(0)!;
  if (code < 128) return character;
  let first = code;
  while (/\p{Nd}/u.test(String.fromCodePoint(first - 1))) first -= 1;
  return String((code - first) % 10);
}

/** Normalize a level as Python's Decimal constructor does before ordering fitted levels. */
export function levelDecimal(label: string): string | null {
  const text = label
    .replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu, '')
    .replaceAll('_', '')
    .replace(/\p{Nd}/gu, asciiDigit);
  const match = DECIMAL.exec(text);
  if (!match) return null;
  const { digits, exponent } = decimalParts(match);
  const adjusted = exponent + BigInt(Math.max(0, digits.length - 1));
  // MIN_ETINY limits the last digit and MAX_EMAX the first significant digit.
  return exponent < BigInt('-1999999999999999997') || adjusted > BigInt('999999999999999999')
    ? null
    : text;
}

function parseDecimal(text: string) {
  const match = DECIMAL.exec(text.trim());
  if (!match) throw new Error(`Not a decimal: ${text}`);
  const { digits, exponent } = decimalParts(match);
  if (!digits) return { sign: 0, digits, power: BigInt(0) };
  return {
    sign: match[1] === '-' ? -1 : 1,
    digits,
    power: BigInt(digits.length) + exponent,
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
