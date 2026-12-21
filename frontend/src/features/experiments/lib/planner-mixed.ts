import type { DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { Factor } from '@/lib/api/endpoints/experiment-design';

export type Mixed = NonNullable<DesignProposalPreview['proposals'][number]['mixed']>;

export function mixedComparison(
  { term, levels, at }: Mixed['comparisons'][number],
  factors: Pick<Factor, 'id' | 'name'>[]
) {
  const name = (id: string) => factors.find((factor) => factor.id === id)!.name;
  const [first, second] = levels.map((label) => `“${label}”`);
  const [x, y] = term.map(name);
  if (second) {
    if (y) return `${x} change (high − low) for ${first} minus the change for ${second}`;
    const [axis] = Object.keys(at);
    return `${first} minus ${second} at ${axis ? `${name(axis)} ${at[axis]}` : 'numeric midpoints'}`;
  }
  const contrast = !y
    ? `${x} high minus low`
    : term[0] === term[1]
      ? `${x} endpoint average minus midpoint`
      : `${x} change (high − low) at high ${y} minus the change at low ${y}`;
  return `${contrast} · ${first ?? 'equal weight per label'}`;
}
