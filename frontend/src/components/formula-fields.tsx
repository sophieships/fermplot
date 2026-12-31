import { MetricPicker } from '@/components/metric-picker';
import { Input } from '@/components/ui/input';
import {
  type FormulaDraft,
  type Operand,
  observedLabels,
  pointLabels,
} from '@/lib/quantity-formula';
import { sortedJson } from '@/lib/sorted-json';

const operations = {
  ...observedLabels,
  ...pointLabels,
  'change_difference:v1': 'Subtract another two-point change',
  'ratio:v1': 'Divide by',
  'difference:v1': 'Subtract',
  'sum:v1': 'Add',
  'scale:v1': 'Multiply by a factor',
  'linear:v1': 'Convert each reading',
  'series_ratio:v1': 'Divide paired readings',
  'series_difference:v1': 'Subtract paired readings',
};

function calculationUnit(
  { operation, factorUnit }: FormulaDraft,
  basis: string,
  units: Record<string, string | undefined>
) {
  const symbol = Object.keys(units).find((key) => units[key] === basis);
  if (operation === 'viable_area:v1' && symbol !== 'cells/L' && symbol !== '10^6 cells/mL')
    return undefined;
  if (operation === 'area:v1' || operation === 'viable_area:v1') {
    const areas: Record<string, string> = {
      'g/L': 'g·h/L',
      mM: 'mM·h',
      'cells/L': 'cells·day/L',
      '10^6 cells/mL': '10^6 cell day/mL',
    };
    return units[areas[symbol ?? '']];
  }
  if (operation in observedLabels) return units[operation === 'episodes:v1' ? '1' : 'h'];
  if (operation === 'two_point_log_rate:v1') return units['1/h'];
  if (operation === 'two_point_rate:v1') return units[symbol + '/h'];
  if (operation === 'ratio:v1' || operation === 'series_ratio:v1' || operation === 'log_change:v1')
    return units['1'];
  if ((operation === 'linear:v1' || operation === 'scale:v1') && factorUnit === 'g/L per OD')
    return units['g/L'];
  return basis;
}

export function FormulaFields({
  draft,
  choices,
  changes,
  series,
  source,
  suspect,
  units,
  basis,
  interval,
  name,
  onChange,
}: {
  draft: FormulaDraft;
  choices: Operand[];
  changes: Operand[];
  series?: Operand[];
  source?: Operand['input']['source_kind'];
  suspect?: boolean;
  units: Record<string, string | undefined>;
  basis: string;
  interval: boolean;
  name: string;
  onChange: (next: FormulaDraft) => void;
}) {
  const update = (patch: Partial<FormulaDraft>) => {
    const next = { ...draft, ...patch };
    const outputId = calculationUnit(next, basis, units);
    onChange({ ...next, outputId, leftName: name.slice(0, 100) });
  };
  const gated = draft.operation === 'viable_area:v1';
  const paired = draft.operation.startsWith('series_') || gated;
  const subtractChanges = draft.operation === 'change_difference:v1';
  const options = gated
    ? (series ?? []).filter((s) => s.unit_id === units['%'])
    : subtractChanges
      ? changes
      : paired
        ? (series ?? [])
        : choices;
  const selected = options.findIndex(
    (item) =>
      draft.right &&
      (gated
        ? sortedJson(item.input) === sortedJson(draft.right.input)
        : sortedJson(item) === sortedJson(draft.right))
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
      {draft.operation in observedLabels ? (
        <>
          {draft.operation !== 'after_peak:v1' && draft.operation !== 'area:v1' && (
            <>
              <label className="grid gap-1">
                Condition
                <select
                  className="h-9 rounded-md border bg-background px-2"
                  value={draft.comparison}
                  onChange={(e) =>
                    update({ comparison: e.target.value as FormulaDraft['comparison'] })
                  }
                >
                  <option value="at_least">At least</option>
                  <option value="above">Above</option>
                  <option value="below">Below</option>
                  <option value="at_most">At most</option>
                </select>
              </label>
              <label className="grid gap-1">
                {gated ? 'Viability at both ends (%)' : 'Threshold in reading units'}
                <Input
                  type="number"
                  step="any"
                  value={draft.threshold}
                  onChange={(e) => update({ threshold: e.target.value })}
                />
              </label>
            </>
          )}
          {(draft.operation === 'duration:v1' || draft.operation === 'area:v1' || gated) && (
            <label className="grid gap-1">
              Maximum gap (h)
              <Input
                type="number"
                step="any"
                min="0"
                value={draft.gap}
                onChange={(e) => update({ gap: e.target.value })}
              />
            </label>
          )}
        </>
      ) : null}
      {draft.operation in observedLabels && !gated ? null : draft.operation in pointLabels ? (
        !interval && <div role="alert">Select an interval with the two exact reading times.</div>
      ) : draft.operation === 'scale:v1' || draft.operation === 'linear:v1' ? (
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
                  placeholder={gated ? 'Choose cell viability (%)' : 'Choose a second series'}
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
                <label className="grid gap-1">
                  {gated ? 'Viability series (%)' : paired ? 'Second series' : 'Second quantity'}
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
                  <div role="alert">
                    {gated
                      ? 'Add cell viability in percent or use the density integral alone.'
                      : subtractChanges
                        ? 'Declare the other two-point change first.'
                        : 'Declare a last value, mean, minimum or maximum first.'}
                  </div>
                )}
              </>
            )}
            {gated && draft.right && draft.right.unit_id !== units['%'] && (
              <div role="alert">Choose cell viability in percent.</div>
            )}
            {!gated && draft.right && draft.right.unit_id !== basis && (
              <div role="alert">Choose two quantities in the same unit.</div>
            )}
          </>
        )
      )}
      {draft.operation && !draft.outputId && (
        <div role="alert">
          {gated
            ? 'Choose viable cell density in cells/L or million cells/mL.'
            : draft.operation === 'two_point_log_rate:v1'
              ? 'Ask an administrator to activate the 1/h rate unit.'
              : 'No result unit is available. Choose a compatible reading unit or calculation.'}
        </div>
      )}
    </div>
  );
}
