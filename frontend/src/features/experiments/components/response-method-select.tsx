import { Label } from '@/components/ui/label';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { MethodNameSchema } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';

type MethodOption = { value: string; label: string };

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
  rateAvailable,
  balanceMethods = [],
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  rateAvailable: boolean;
  balanceMethods?: readonly BalanceMethodOption[];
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
        {MethodNameSchema.options
          .filter((method) => method !== 'rate:v1' || rateAvailable || value === method)
          .map((method) => methodOption({ value: method, label: METHOD_LABELS[method] }))}
        {balanceMethods.length > 0 && (
          <optgroup label="Balances">
            {balanceMethods.map(({ method }) =>
              methodOption({ value: method, label: METHOD_LABELS[method] })
            )}
          </optgroup>
        )}
      </select>
    </div>
  );
}
