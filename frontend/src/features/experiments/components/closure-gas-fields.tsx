import { Label } from '@/components/ui/label';
import { humanizeCode } from '@/lib/status';
import { CLOSURE_GASES, type ClosureDraft } from '../lib/closure-drafts';
import { designSelectClass } from '../lib/design-utils';

type GasFields = Pick<ClosureDraft, 'gas' | 'absentGases'>;

export function ClosureGasFields({
  id,
  draft,
  disabled,
  onChange,
}: {
  id: string;
  draft: GasFields;
  disabled: boolean;
  onChange: (fields: GasFields) => void;
}) {
  const form = draft.gas?.form;
  return (
    <div className="space-y-3">
      <div className="max-w-sm">
        <Label htmlFor={id}>Gas form</Label>
        <select
          id={id}
          className={designSelectClass}
          disabled={disabled}
          value={form ?? ''}
          onChange={(event) =>
            onChange({
              gas:
                event.target.value === 'from_run_declaration'
                  ? { form: 'from_run_declaration' }
                  : undefined,
              absentGases: [],
            })
          }
        >
          <option value="">No gas form specified</option>
          <option value="from_run_declaration">From run declaration</option>
          {form && form !== 'from_run_declaration' && (
            <option value={form}>{humanizeCode(form)}</option>
          )}
        </select>
      </div>
      {!form && (
        <div className="flex flex-wrap gap-3">
          {CLOSURE_GASES.map((gas) => (
            <label key={gas} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={draft.absentGases.includes(gas)}
                disabled={disabled}
                onChange={(event) =>
                  onChange({
                    gas: undefined,
                    absentGases: event.target.checked
                      ? [...draft.absentGases, gas]
                      : draft.absentGases.filter((code) => code !== gas),
                  })
                }
              />
              {humanizeCode(gas)} absent
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
