type Slot = 'run' | 'skip';

/** Reads the run name from a file name, or null when the template does not fit it exactly once. */
export type FileNameMatcher = (name: string) => string | null;

const PLACEHOLDER = /\{([^{}]*)\}/g;
const SHORTEST: Readonly<Record<Slot, number>> = { run: 1, skip: 0 };

type Span = readonly [number, number];

function fromLeft(name: string, literals: string[], slots: Slot[], lo: number, hi: number) {
  const spans: Span[] = [];
  let at = lo;
  for (let index = 0; index < slots.length - 1; index += 1) {
    const literal = literals[index + 1];
    const found = name.indexOf(literal, at + SHORTEST[slots[index]]);
    if (found < 0 || found + literal.length > hi) return null;
    spans.push([at, found]);
    at = found + literal.length;
  }
  if (hi - at < SHORTEST[slots[slots.length - 1]]) return null;
  return [...spans, [at, hi] as const];
}

function fromRight(name: string, literals: string[], slots: Slot[], lo: number, hi: number) {
  const spans: Span[] = [];
  let at = hi;
  for (let index = slots.length - 1; index > 0; index -= 1) {
    const literal = literals[index];
    const latest = at - SHORTEST[slots[index]] - literal.length;
    const found = latest < lo ? -1 : name.lastIndexOf(literal, latest);
    if (found < lo) return null;
    spans.unshift([found + literal.length, at]);
    at = found;
  }
  if (at - lo < SHORTEST[slots[0]]) return null;
  return [[lo, at] as const, ...spans];
}

/**
 * Compiles a template such as `{run}_{skip}.csv` into a matcher, or returns why it cannot.
 * Text outside the placeholders is matched literally. A name the template fits in more than
 * one way, so that the run name is not settled, does not fit.
 */
export function compileTemplate(template: string): FileNameMatcher | string {
  const literals: string[] = [];
  const slots: Slot[] = [];
  let rest = 0;
  for (const found of template.matchAll(PLACEHOLDER)) {
    const slot = found[1];
    if (slot !== 'run' && slot !== 'skip') return `{${slot}} is not a placeholder.`;
    const literal = template.slice(rest, found.index);
    if (slots.length > 0 && literal === '') return 'Put text between two placeholders.';
    literals.push(literal);
    slots.push(slot);
    rest = found.index + found[0].length;
  }
  literals.push(template.slice(rest));
  const run = slots.indexOf('run');
  if (run < 0 || slots.lastIndexOf('run') !== run) return 'Use {run} exactly once.';
  const [first, last] = [literals[0], literals[literals.length - 1]];
  return (name) => {
    const lo = first.length;
    const hi = name.length - last.length;
    if (!name.startsWith(first) || !name.endsWith(last) || hi < lo) return null;
    const left = fromLeft(name, literals, slots, lo, hi);
    const right = left && fromRight(name, literals, slots, lo, hi);
    if (!left || !right || left[run][0] !== right[run][0] || left[run][1] !== right[run][1]) {
      return null;
    }
    return name.slice(...left[run]).trim() || null;
  };
}
