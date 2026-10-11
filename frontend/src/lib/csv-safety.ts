// OWASP's formula triggers. TAB and CR too: a reader that trims them hands the trigger
// behind them to the parser. LF is not on the list.
const FORMULA_TRIGGERS = new Set(['=', '+', '-', '@', '\t', '\r']);
// A signed or exponent number is data, not a formula; strict so "-1,000" and "-inf" are still ticked.
const NUMERIC = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/** Prefix text a spreadsheet would evaluate. Mirrors `safe_cell` in `backend/app/services/csv_safety.py`. */
export function formulaSafe(text: string): string {
  // Leading spaces do not stop a spreadsheet evaluating what follows, so the trigger is
  // looked for behind them. Only trailing whitespace is dropped, and only for the numeric test.
  const probe = text.replace(/^ +/, '');
  if (FORMULA_TRIGGERS.has(probe.slice(0, 1)) && !NUMERIC.test(probe.trimEnd())) {
    return `'${text}`;
  }
  return text;
}
