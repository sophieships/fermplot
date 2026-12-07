import { humanizeCode } from '@/lib/status';
import { CLOSURE_GASES, type ClosureDraft } from '../lib/closure-drafts';

export function AbsentGasFields({
  draft,
  disabled,
  onChange,
}: {
  draft: Pick<ClosureDraft, 'gas' | 'absentGases'>;
  disabled: boolean;
  onChange: (gases: ClosureDraft['absentGases']) => void;
}) {
  if (draft.gas) return null;
  return (
    <div className="flex flex-wrap gap-3">
      {CLOSURE_GASES.map((gas) => (
        <label key={gas} className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={draft.absentGases.includes(gas)}
            disabled={disabled}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...draft.absentGases, gas]
                  : draft.absentGases.filter((code) => code !== gas)
              )
            }
          />
          {humanizeCode(gas)} absent
        </label>
      ))}
    </div>
  );
}
