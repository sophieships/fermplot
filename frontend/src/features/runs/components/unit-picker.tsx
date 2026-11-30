'use client';

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { formatUnitSymbol } from '@/lib/units';
import type { UnitSummary } from '@/lib/validation/units.schema';
import { useCompatibleUnits } from '../hooks/use-compatible-units';
import { useUnitList } from '../hooks/use-unit-symbols';

function unitLabel(unit: UnitSummary): string {
  const symbol = formatUnitSymbol(unit.symbol) ?? unit.symbol;
  return unit.name.toLowerCase() === unit.symbol.toLowerCase()
    ? symbol
    : `${symbol} (${unit.name})`;
}

/**
 * The units that convert to a metric's canonical unit, or every unit for a metric with
 * none. Until the metric loads, the chosen unit is shown as it stands.
 */
export function UnitPicker({
  metricCode,
  value,
  onValueChange,
  disabled,
  ariaLabel,
}: {
  metricCode: string | null;
  value: string;
  onValueChange: (unitId: string) => void;
  disabled: boolean;
  ariaLabel: string;
}): React.ReactElement | null {
  const units = useCompatibleUnits(metricCode);
  const catalogue = useUnitList();
  if (units.length === 0) {
    const chosen = catalogue?.find((unit) => unit.id === value);
    return chosen ? (
      <span className="text-sm" aria-label={ariaLabel}>
        {unitLabel(chosen)}
      </span>
    ) : null;
  }

  return (
    <Select value={value} onValueChange={onValueChange} disabled={disabled}>
      <SelectTrigger size="sm" className="w-40" aria-label={ariaLabel}>
        <SelectValue placeholder="Set unit…" />
      </SelectTrigger>
      <SelectContent>
        {units.map((unit) => (
          <SelectItem key={unit.id} value={unit.id}>
            {unitLabel(unit)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
