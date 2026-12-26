import { niceExtent, numericExtent } from '@/lib/numeric-extent';

export function plotExtent(values: number[]) {
  const extent = numericExtent(values);
  if (!extent) return null;
  const [low, high] = extent;
  const pad = (high - low || Math.abs(low) || 1) * 0.08;
  return niceExtent([low - pad, high + pad]) ?? niceExtent(extent);
}

export function coincidentPointOffset(index: number, count: number) {
  return (index - (count - 1) / 2) * Math.min(4, 40 / Math.max(1, count - 1));
}
