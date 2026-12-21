import type { Factor } from '@/lib/api/endpoints/experiment-design';
import { designSelectClass } from '../lib/design-utils';
import type { PlannerDraft } from '../lib/planner-draft';
import { mixedComparison } from '../lib/planner-mixed';

type Category = NonNullable<PlannerDraft['category']>;
type Props = {
  category: Category;
  factors: Factor[];
  term: string;
  update: (change: Partial<PlannerDraft>) => void;
};

export function CategoryFields({ category, factors, term, update }: Props) {
  const factor = factors.find(({ id }) => id === category.factor_id)!;
  const labels = factor.active_version.levels!;
  const directed = term.split(',').includes(factor.id);
  function select(key: 'levels' | 'pair', index: number, title: string) {
    const order = category[key];
    return (
      <label key={index} className="flex min-w-0 items-center gap-2">
        <span className="shrink-0">{title}</span>
        <select
          className={designSelectClass}
          value={order[index]}
          onChange={(event) => {
            const value = event.target.value;
            const next = order.map((label, i) =>
              i === index ? value : label === value ? order[index] : label
            );
            update({ category: { ...category, [key]: next } });
          }}
        >
          {labels.map((label) => (
            <option key={label} value={label}>
              {label}
            </option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <fieldset className="min-w-0 space-y-2 border-t pt-2">
      <legend className="max-w-full pr-2 font-medium wrap-anywhere">
        {factor.name} · allocation order
      </legend>
      <div className="grid min-w-0 gap-2 @min-[28rem]:grid-cols-2 @min-[44rem]:grid-cols-3">
        {category.levels.map((_, index) => select('levels', index, `Position ${index + 1}`))}
      </div>
      <div className="text-xs text-muted-foreground whitespace-pre-wrap wrap-anywhere">
        Non-center runs and numeric centers each start at position 1 ·{' '}
        {category.levels.map((label) => `“${label}”`).join(' → ')}.
      </div>
      {directed && (
        <div className="grid min-w-0 gap-2 @min-[28rem]:grid-cols-2">
          {select('pair', 0, 'First level')}
          {select('pair', 1, 'Subtract level')}
        </div>
      )}
    </fieldset>
  );
}

export function MixedDirection({ category, factors, term }: Omit<Props, 'update'>) {
  const ids = term.split(',');
  const levels = ids.includes(category.factor_id) ? category.pair : [];
  return (
    <span className="whitespace-pre-wrap wrap-anywhere">
      {mixedComparison({ term: ids, levels, at: {} }, factors)}.
      {ids.some((id) => id !== category.factor_id) &&
        factors.some(({ kind, id }) => kind === 'numeric' && !ids.includes(id)) &&
        ' Hold other numeric factors at their midpoints.'}
    </span>
  );
}
