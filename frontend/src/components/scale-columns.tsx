import {
  createContext,
  type Dispatch,
  type PropsWithChildren,
  type SetStateAction,
  useContext,
  useState,
} from 'react';
import type { RunScale } from '@/lib/api/endpoints/run-scale';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';

type Mean = RunScale['means'][number];
type Metric = Mean['metric'];

export function formatScaleMean(mean: Mean, showUnit: boolean) {
  if (mean.metric !== 'reynolds_number')
    return formatMeasurement(mean.value, showUnit ? mean.unit : null);
  const text = formatMeasurementValue(mean.value);
  return !text.includes('e') && Number(text) >= 1000 ? formatCount(Number(text)) : text;
}

const labels = {
  tip_speed: 'Tip speed (m/s)',
  power_per_volume: 'Ungassed power per volume (W/m³)',
  reynolds_number: 'Reynolds number',
  vvm: 'Gas flow per volume (vvm)',
  superficial_gas_velocity: 'Superficial gas velocity (m/s)',
} satisfies Record<Metric, string>;

const metrics = Object.keys(labels) as Metric[];

const Selection = createContext<[Metric[], Dispatch<SetStateAction<Metric[]>>] | null>(null);

export function ScaleScope({ children }: PropsWithChildren) {
  const selection = useState<Metric[]>([]);
  return <Selection.Provider value={selection}>{children}</Selection.Provider>;
}

export function useOmittedScale() {
  return useContext(Selection)?.[0];
}

export function useVisibleScale() {
  const omitted = useOmittedScale();
  return metrics
    .filter((key) => !omitted?.includes(key))
    .map((metric) => ({ metric, label: labels[metric] }));
}

export function ScaleColumns() {
  const selection = useContext(Selection);
  if (!selection) return null;
  const [omitted, setOmitted] = selection;
  return (
    <fieldset className="flex flex-wrap gap-x-4 gap-y-2 py-2 text-sm">
      <legend className="sr-only">Equipment columns</legend>
      {metrics.map((metric) => (
        <label key={metric} className="flex min-h-6 items-center gap-2">
          <input
            type="checkbox"
            checked={!omitted.includes(metric)}
            onChange={(e) =>
              setOmitted(
                e.target.checked ? omitted.filter((key) => key !== metric) : [...omitted, metric]
              )
            }
          />
          {labels[metric]}
        </label>
      ))}
    </fieldset>
  );
}
