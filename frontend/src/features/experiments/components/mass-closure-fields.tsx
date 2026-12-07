import type { ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type {
  BalanceMethodOption,
  BalanceMethodsRead,
  BalanceRoleOption,
} from '@/lib/api/endpoints/balance-methods';
import type { BalanceDraft } from '../lib/balance-drafts';
import { designSelectClass } from '../lib/design-utils';
import {
  DENSITY_FORM_LABELS,
  DENSITY_FORMS,
  MASS_VOLUME_LABELS,
  type MassClosureDraft,
  massVolumeOptions,
} from '../lib/mass-closure-drafts';
import { AbsentGasFields } from './absent-gas-fields';
import { BalanceRoleField } from './balance-role-field';

const densityLabels = {
  density: 'Density (g/L)',
  densitySource: 'Density source',
  densityStart: 'Density start (hours)',
  densityEnd: 'Density end (hours)',
};

export function MassClosureFields({
  experimentId,
  id,
  draft,
  inputs,
  option,
  solutionKind,
  disabled,
  errorsFor,
  renderRole,
  onChange,
}: {
  experimentId: string;
  id: string;
  draft: MassClosureDraft;
  inputs: BalanceDraft['inputs'];
  option: BalanceMethodOption;
  solutionKind: BalanceMethodsRead['solution_quantity_kind'];
  disabled: boolean;
  errorsFor: (key: string) => string[];
  renderRole: (role: BalanceRoleOption) => ReactNode;
  onChange: (draft: MassClosureDraft, inputs?: BalanceDraft['inputs']) => void;
}) {
  const sources = massVolumeOptions(option);
  const source = sources.find(({ volume_source }) => volume_source === draft.volumeSource);
  const metrics = useSelectedMetrics(
    draft.solutions.flatMap(({ input }) => (input ? [input.metricId] : []))
  );
  const volumeErrors = errorsFor('volume_source');
  const densityFields: (keyof typeof densityLabels)[] =
    draft.densityForm === 'constant'
      ? ['density', 'densitySource']
      : draft.densityForm === 'value'
        ? ['density', 'densityStart', 'densityEnd']
        : [];
  return (
    <fieldset className="min-w-0 space-y-3" disabled={disabled}>
      <legend className="text-sm font-medium">Mass closure</legend>
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor={`${id}-volume-source`}>Volume source</Label>
          <select
            id={`${id}-volume-source`}
            className={designSelectClass}
            aria-required="true"
            aria-invalid={volumeErrors.length ? true : undefined}
            aria-describedby={volumeErrors.length ? `${id}-volume-errors` : undefined}
            value={draft.volumeSource ?? ''}
            onChange={(event) => {
              const next = sources.find(
                ({ volume_source }) => volume_source === event.target.value
              );
              const nextInputs = { ...inputs };
              for (const { role } of source?.roles ?? [])
                if (!next?.roles.some((option) => option.role === role)) delete nextInputs[role];
              onChange(
                { ...draft, volumeSource: next?.volume_source ?? null, tare: '' },
                nextInputs
              );
            }}
          >
            <option value="">Choose a volume source</option>
            {sources.map(({ volume_source }) => (
              <option key={volume_source} value={volume_source}>
                {MASS_VOLUME_LABELS[volume_source]}
              </option>
            ))}
          </select>
          {volumeErrors.length > 0 && (
            <div id={`${id}-volume-errors`} role="alert" className="text-destructive text-sm">
              {volumeErrors.map((error) => (
                <p key={error}>{error}</p>
              ))}
            </div>
          )}
        </div>
        {draft.volumeSource === 'weight_over_density' && (
          <div>
            <Label htmlFor={`${id}-tare`}>Tare (g)</Label>
            <Input
              id={`${id}-tare`}
              inputMode="decimal"
              aria-required="true"
              aria-describedby={`${id}-tare-note`}
              value={draft.tare}
              onChange={(event) => onChange({ ...draft, tare: event.target.value })}
            />
            <p id={`${id}-tare-note`} className="text-muted-foreground text-xs">
              Enter 0 when the scale is tared to the broth.
            </p>
          </div>
        )}
      </div>
      {source?.roles.map(renderRole)}
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor={`${id}-density-form`}>Density form</Label>
          <select
            id={`${id}-density-form`}
            className={designSelectClass}
            aria-required="true"
            value={draft.densityForm ?? ''}
            onChange={(event) => {
              const densityForm = DENSITY_FORMS.find((form) => form === event.target.value) ?? null;
              const nextInputs = { ...inputs };
              if (densityForm !== 'series') delete nextInputs.density;
              onChange({ ...draft, densityForm }, nextInputs);
            }}
          >
            <option value="">Choose a density form</option>
            {DENSITY_FORMS.map((form) => (
              <option key={form} value={form}>
                {DENSITY_FORM_LABELS[form]}
              </option>
            ))}
          </select>
        </div>
        {densityFields.map((key) => (
          <div key={key}>
            <Label htmlFor={`${id}-${key}`}>{densityLabels[key]}</Label>
            <Input
              id={`${id}-${key}`}
              inputMode={key === 'densitySource' ? 'text' : 'decimal'}
              aria-required="true"
              value={draft[key]}
              onChange={(event) => onChange({ ...draft, [key]: event.target.value })}
            />
          </div>
        ))}
      </div>
      {draft.densityForm === 'series' && source?.density_role && renderRole(source.density_role)}
      {draft.solutions.map((row, index) => {
        const rowId = `${id}-solution-${row.id}`;
        const update = (patch: Partial<typeof row>) =>
          onChange({
            ...draft,
            solutions: draft.solutions.map((current) =>
              current.id === row.id ? { ...row, ...patch } : current
            ),
          });
        return (
          <fieldset key={row.id} className="min-w-0 space-y-3 rounded-md border p-3">
            <legend className="px-1 text-sm font-medium">Solution {index + 1}</legend>
            <div className="flex flex-wrap items-end gap-3">
              <div className="max-w-sm">
                <Label htmlFor={`${rowId}-name`}>Name</Label>
                <Input
                  id={`${rowId}-name`}
                  value={row.name}
                  aria-required="true"
                  onChange={(event) => update({ name: event.target.value })}
                />
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  onChange({
                    ...draft,
                    solutions: draft.solutions.filter(({ id }) => id !== row.id),
                  })
                }
              >
                Remove solution
              </Button>
            </div>
            <BalanceRoleField
              experimentId={experimentId}
              id={rowId}
              option={{ label: 'Delivered mass', quantity_kind: solutionKind }}
              input={row.input}
              metric={metrics.data.find(({ id }) => id === row.input?.metricId)}
              disabled={disabled}
              filterPending={false}
              errors={errorsFor(`solutions.${row.name}`)}
              onChange={(input) => update({ input })}
            />
          </fieldset>
        );
      })}
      <Button
        type="button"
        size="sm"
        variant="outline"
        onClick={() =>
          onChange({
            ...draft,
            solutions: [...draft.solutions, { id: crypto.randomUUID(), name: '' }],
          })
        }
      >
        Add solution
      </Button>
      <AbsentGasFields
        draft={draft}
        disabled={disabled}
        onChange={(absentGases) => onChange({ ...draft, absentGases })}
      />
    </fieldset>
  );
}
