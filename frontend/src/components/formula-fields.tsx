import { MetricPicker } from '@/components/metric-picker';
import { Input } from '@/components/ui/input';
import type { FormulaDraft, Operand } from '@/lib/quantity-formula';
import { sortedJson } from '@/lib/sorted-json';

const operations = {
  'ratio:v1': 'Divide by',
  'difference:v1': 'Subtract',
  'sum:v1': 'Add',
  'scale:v1': 'Multiply by a factor',
  'linear:v1': 'Convert each reading',
  'series_ratio:v1': 'Divide paired readings',
  'series_difference:v1': 'Subtract paired readings',
};

export function FormulaFields({
  draft,
  choices,
  series,
  source,
  suspect,
  units,
  basis,
  name,
  onChange,
}: {
  draft: FormulaDraft;
  choices: Operand[];
  series?: Operand[];
  source?: Operand['input']['source_kind'];
  suspect?: boolean;
  units: Record<string, string | undefined>;
  basis: string;
  name: string;
  onChange: (next: FormulaDraft) => void;
}) {
  const update = (patch: Partial<FormulaDraft>) => {
    const next = { ...draft, ...patch };
    const outputId =
      next.operation === 'ratio:v1' || next.operation === 'series_ratio:v1'
        ? units['1']
        : (next.operation === 'scale:v1' || next.operation === 'linear:v1') &&
            next.factorUnit === 'g/L per OD'
          ? units['g/L']
          : basis;
    onChange({ ...next, outputId, leftName: name.slice(0, 100) });
  };
  const paired = draft.operation.startsWith('series_');
  const options = paired ? (series ?? []) : choices;
  const selected = options.findIndex(
    (item) => draft.right && sortedJson(item) === sortedJson(draft.right)
  );
  return (
    <div className="flex flex-wrap items-end gap-3 text-sm">
      <label className="grid gap-1">
        Calculation step
        <select
          className="h-9 rounded-md border bg-background px-2"
          value={draft.operation}
          onChange={(e) =>
            update({ operation: e.target.value as FormulaDraft['operation'], right: null })
          }
        >
          <option value="">Keep the number</option>
          {Object.entries(operations).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {draft.operation === 'scale:v1' || draft.operation === 'linear:v1' ? (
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
          {draft.operation === 'linear:v1' && (
            <label className="grid gap-1">
              Intercept in result units
              <Input
                type="number"
                step="any"
                value={draft.intercept}
                onChange={(e) => update({ intercept: e.target.value })}
              />
            </label>
          )}
        </>
      ) : (
        draft.operation && (
          <>
            {paired && !series ? (
              <div>
                <MetricPicker
                  label={draft.right?.name}
                  placeholder="Choose a second series"
                  selectedIds={draft.right ? [draft.right.input.metric_id] : []}
                  onSelect={(m) => {
                    update({
                      right: {
                        name: m.display_name.slice(0, 100),
                        method: 'last:v1',
                        unit_id: m.default_unit_id ?? '',
                        input: {
                          metric_id: m.id,
                          source_kind: source ?? 'measurements',
                          assay_method: null,
                          acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
                        },
                        quality: suspect ? ['good', 'suspect'] : ['good'],
                        window: { kind: 'all' },
                      },
                    });
                  }}
                />
              </div>
            ) : (
              <>
                {' '}
                <label className="grid gap-1">
                  {paired ? 'Second series' : 'Second quantity'}
                  <select
                    className="h-9 rounded-md border bg-background px-2"
                    value={selected}
                    onChange={(e) => update({ right: options[Number(e.target.value)] })}
                  >
                    <option value={-1} disabled>
                      {draft.right ? draft.right.name + ' · saved definition' : 'Choose a number'}
                    </option>
                    {options.map((item, i) => (
                      <option value={i} key={item.name}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </label>
                {!options.length && !draft.right && (
                  <div role="alert">Declare a last value, mean, minimum or maximum first.</div>
                )}
              </>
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
