import { FieldList } from '@/components/field-list';
import type { AnalysisChoicesRead } from '@/lib/api/endpoints/analysis-choices';
import type { ResponseEffects } from '@/lib/api/endpoints/study-results';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import { effectsModelLabels } from '../lib/analysis-plan-display';

type Choice = ResponseEffects['choices'][number];

function choiceOrigin(origin: Choice['origin'], labels?: AnalysisChoicesRead['labels']): string {
  switch (origin.kind) {
    case 'convention':
      return `Convention v${origin.version}`;
    case 'default':
      return `Rule ${origin.rule_id} v${origin.rule_version}`;
    case 'guarantee':
      return 'Guarantee';
    case 'person':
      return [
        origin.actor,
        origin.analysis_plan_revision == null
          ? (labels?.levels[origin.level] ?? humanizeCode(origin.level))
          : `Analysis plan revision ${origin.analysis_plan_revision}`,
        formatTimestamp(origin.time),
      ].join(' · ');
  }
}

function choiceValue(value: Choice['value']): string {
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
}: {
  choices: Choice[];
  register?: AnalysisChoicesRead;
  analysisPlanRevision?: number | null;
}) {
  return (
    <details className="rounded-md border px-3 py-2 text-sm">
      <summary className="cursor-pointer font-medium">Choices</summary>
      {analysisPlanRevision != null && (
        <p className="mt-2 font-medium">Analysis plan revision {analysisPlanRevision}</p>
      )}
      <dl className="mt-2 divide-y">
        {choices.map(({ key, value, origin }) => {
          const entry = register?.choices[key];
          const rule = entry && 'rule' in entry ? entry.rule : undefined;
          return (
            <div
              key={origin.kind === 'person' ? `${key}-${origin.analysis_plan_revision ?? ''}` : key}
              className="grid gap-1 py-2 sm:grid-cols-2"
            >
              <dt className="font-medium">{entry?.label ?? humanizeCode(key)}</dt>
              <dd className="min-w-0 wrap-anywhere">
                {key === 'effects_factor_coding' ? <FieldList value={value} /> : choiceValue(value)}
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
