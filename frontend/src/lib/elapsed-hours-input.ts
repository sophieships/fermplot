/** Empty bounds are open. Invalid bounds must never select all measurements. */
export function parseElapsedHours(value: string): number | null | undefined {
  const text = value.trim();
  if (!text) return null;
  if (!/^[+-]?(?:\d+[.,]?\d*|[.,]\d+)(?:[eE][+-]?\d+)?$/.test(text)) return undefined;
  const hours = Number(text.replace(',', '.'));
  return Number.isFinite(hours) ? hours : undefined;
}
