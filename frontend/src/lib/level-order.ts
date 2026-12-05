export type LevelOrder = number | string;

export function compareLevelOrder(left: LevelOrder, right: LevelOrder): number {
  if (typeof left === 'number' && typeof right === 'number') return left - right;
  return String(left).localeCompare(String(right), undefined, { numeric: true });
}
