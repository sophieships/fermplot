import { Label } from '@/components/ui/label';
import { designSelectClass } from '../lib/design-utils';

type MethodOption = { value: string; label: string };
type MethodGroup = { label: string; options: readonly MethodOption[] };

function methodOption({ value, label }: MethodOption) {
  return (
    <option key={value} value={value}>
      {label}
    </option>
  );
}

export function ResponseMethodSelect({
  id,
  value,
  options,
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  options: readonly (MethodOption | MethodGroup)[];
  disabled: boolean;
  onChange: (method: string) => void;
}) {
  return (
    <div>
      <Label htmlFor={`${id}-method`}>Calculation</Label>
      <select
        id={`${id}-method`}
        className={designSelectClass}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map((option) =>
          'options' in option ? (
            <optgroup key={option.label} label={option.label}>
              {option.options.map(methodOption)}
            </optgroup>
          ) : (
            methodOption(option)
          )
        )}
      </select>
    </div>
  );
}
