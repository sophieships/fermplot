import { Input } from '@/components/ui/input';
import type { FormulaDraft, Operand } from '@/lib/quantity-formula';
import { sortedJson } from '@/lib/sorted-json';

const operations = {
  'ratio:v1': 'Divide by',
  'difference:v1': 'Subtract',
  'sum:v1': 'Add',
  'scale:v1': 'Multiply by a factor',
};

export function FormulaFields({
  draft,
  choices,
  units,
  basis,
  name,
  onChange,
}: {
  draft: FormulaDraft;
  choices: Operand[];
  units: Record<string, string | undefined>;
  basis: string;
  name: string;
  onChange: (next: FormulaDraft) => void;
}) {
  const update = (patch: Partial<FormulaDraft>) => {
    const next = { ...draft, ...patch };
    const outputId =
      next.operation === 'ratio:v1'
        ? units['1']
        : next.operation === 'scale:v1' && next.factorUnit === 'g/L per OD'
          ? units['g/L']
          : basis;
    onChange({ ...next, outputId, leftName: name.slice(0, 100) });
  };
  const selected = choices.findIndex(
    (item) => draft.right && sortedJson(item) === sortedJson(draft.right)
  );
  return (
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">
        After summarizing
        <select
          className="h-9 rounded-md border bg-background px-2"
          value={draft.operation}
          onChange={(e) => update({ operation: e.target.value as FormulaDraft['operation'] })}
        >
          <option value="">Keep the number</option>
          {Object.entries(operations).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {draft.operation === 'scale:v1' ? (
        <>
          <label className="grid gap-1">
            Factor
            <Input
              type="number"
              step="any"
              value={draft.factor}
              onChange={(e) => update({ factor: e.target.value })}
            />
          </label>
          <label className="grid gap-1">
            Factor unit
            <select
              className="h-9 rounded-md border bg-background px-2"
              value={draft.factorUnit}
              onChange={(e) => update({ factorUnit: e.target.value === '1' ? '1' : 'g/L per OD' })}
            >
              <option value="1">Unitless</option>
              <option value="g/L per OD">g/L per OD</option>
            </select>
          </label>
        </>
      ) : (
        draft.operation && (
          <>
            <label className="grid gap-1">
              Second quantity
              <select
                className="h-9 rounded-md border bg-background px-2"
                value={selected}
                onChange={(e) => update({ right: choices[Number(e.target.value)] })}
              >
                <option value={-1} disabled>
                  {draft.right ? draft.right.name + ' · saved definition' : 'Choose a number'}
                </option>
                {choices.map((item, i) => (
                  <option value={i} key={item.name}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            {!choices.length && !draft.right && (
              <div role="alert">Declare a last value, mean, minimum or maximum first.</div>
            )}
            {draft.right && draft.right.unit_id !== basis && (
              <div role="alert">Choose two quantities in the same unit.</div>
            )}
          </>
        )
      )}
      {draft.operation && !draft.outputId && (
        <div role="alert">The result unit is missing from the catalog.</div>
      )}
    </div>
  );
}
