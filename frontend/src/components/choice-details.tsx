import { FieldList } from '@/components/field-list';
import type { AnalysisChoicesRead, ChoiceRecord } from '@/lib/api/endpoints/analysis-choices';
import { choiceLabel, choiceOrigin, effectsModelLabels } from '@/lib/choice-display';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';

function choiceValue(value: ChoiceRecord['value']): string {
  if (value === 'main_effects' || value === 'two_factor_interactions')
    return effectsModelLabels[value];
  if (
    typeof value === 'object' &&
    value !== null &&
    'test_level' in value &&
    'power' in value &&
    typeof value.test_level === 'number' &&
    typeof value.power === 'number'
  ) {
    const level = formatMeasurementValue(100 * value.test_level);
    const power = formatMeasurementValue(100 * value.power);
    return `${level}% test level · ${power}% power`;
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return typeof value === 'string' ? value : JSON.stringify(value);
}

export function ChoiceDetails({
  choices,
  register,
  analysisPlanRevision,
  choicesNotRecorded = 0,
}: {
  choices: (ChoiceRecord & { value_count?: number })[];
  register?: AnalysisChoicesRead;
  analysisPlanRevision?: number | null;
  choicesNotRecorded?: number;
}) {
  return (
    <details className="rounded-md border px-3 py-2 text-sm">
      <summary className="cursor-pointer font-medium">Choices</summary>
      {analysisPlanRevision != null && (
        <p className="mt-2 font-medium">Analysis plan revision {analysisPlanRevision}</p>
      )}
      {choicesNotRecorded > 0 && (
        <p className="mt-2">Choices not recorded for {countLabel(choicesNotRecorded, 'value')}</p>
      )}
      <dl className="mt-2 divide-y">
        {choices.map(({ key, value, origin, value_count }) => {
          const entry = register?.choices[key];
          const rule = entry && 'rule' in entry ? entry.rule : undefined;
          return (
            <div
              key={JSON.stringify([key, value, origin])}
              className="grid gap-1 py-2 sm:grid-cols-2"
            >
              <dt className="font-medium">{choiceLabel(key, register)}</dt>
              <dd className="min-w-0 wrap-anywhere">
                {key === 'effects_factor_coding' ? <FieldList value={value} /> : choiceValue(value)}
                {value_count !== undefined && (
                  <span className="text-muted-foreground text-xs">
                    {' '}
                    · {countLabel(value_count, 'value')}
                  </span>
                )}
                <div className="text-muted-foreground text-xs">
                  {choiceOrigin(origin, register?.labels)}
                </div>
                {origin.kind === 'default' && (
                  <>
                    {rule?.id === origin.rule_id && rule.version === origin.rule_version && (
                      <p className="text-muted-foreground text-xs">{rule.reason}</p>
                    )}
                    {origin.facts.map((fact) => (
                      <div key={fact.name} className="mt-1">
                        <span className="text-muted-foreground text-xs">
                          {register?.labels.facts[fact.name] ?? humanizeCode(fact.name)}
                        </span>
                        <FieldList value={fact.value} />
                      </div>
                    ))}
                  </>
                )}
              </dd>
            </div>
          );
        })}
      </dl>
    </details>
  );
}
