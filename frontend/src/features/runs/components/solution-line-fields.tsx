import { Group, Label as GroupLabel } from '@radix-ui/react-select';
import { IconChevronDown } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebounce } from 'use-debounce';
import { PickerList } from '@/components/picker-list';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { SelectItem } from '@/components/ui/select';
import type { DeclaredSolution, SolutionDeclaration } from '@/lib/api/endpoints/run-solutions';
import { speciesAPI } from '@/lib/api/endpoints/species';
import { runKeys } from '../lib/query-keys';
import { bindFields, Field, NumberField, SelectField, TextField, text } from './declaration-fields';

type Line = SolutionDeclaration['lines'][number];
type Density = SolutionDeclaration['density'];
type ErrorAt = (field: string) => string | undefined;
export type StockSolution = Pick<DeclaredSolution, 'id' | 'declaration'>;

export const MASS_UNITS: readonly string[] = ['g/kg', '% w/w'];
const VOLUME_FRACTION_UNITS: readonly string[] = ['mL/L', '% v/v'];
const UNIT_GROUPS = [
  { label: 'Per volume', units: ['g/L', 'mg/L', '% w/v', 'mM', 'M'] },
  { label: 'Per mass', units: MASS_UNITS },
  { label: 'Volume fraction (v/v)', units: VOLUME_FRACTION_UNITS },
];

export function densityDraft(density?: Density) {
  return {
    form: 'constant' as const,
    g_per_l: text(density?.g_per_l),
    source: density?.source ?? '',
  };
}

export function lineDraft(line?: Line, unresolvedStock?: string) {
  const species = line?.kind === 'species' ? line : null;
  return {
    key: crypto.randomUUID(),
    kind: line?.kind ?? 'species',
    species: species?.species ?? '',
    speciesName: species?.species ?? '',
    solution_id: line?.kind === 'solution' && !unresolvedStock ? line.solution_id : '',
    unresolvedStock,
    used_by_cells: species?.used_by_cells ?? 'default',
    density: densityDraft(species?.density),
    value: text(line?.value),
    unit: line?.unit ?? '',
  };
}

export function lineDeclarationDraft(line: ReturnType<typeof lineDraft>) {
  const { unit, value, kind } = line;
  if (kind === 'solution') return { kind, unit, value, solution_id: line.solution_id };
  return {
    kind,
    unit,
    value,
    species: line.species,
    used_by_cells: line.used_by_cells === 'default' ? undefined : line.used_by_cells,
    density: VOLUME_FRACTION_UNITS.includes(unit) ? line.density : undefined,
  };
}

export function DensityFields({
  id,
  density,
  onChange,
  errorAt,
  required,
  label = 'Density (g/L)',
  sourceLabel = 'Density source',
}: {
  id: string;
  density: ReturnType<typeof densityDraft>;
  onChange: (value: ReturnType<typeof densityDraft>) => void;
  errorAt: ErrorAt;
  required: boolean;
  label?: string;
  sourceLabel?: string;
}) {
  const field = bindFields(id, density, onChange, (key) => errorAt(`density.${key}`));
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <NumberField
        {...field('g_per_l', label, errorAt('density.g_per_l') ?? errorAt('density'))}
        required={required}
      />
      <TextField {...field('source', sourceLabel)} required={required} maxLength={500} />
    </div>
  );
}

function SpeciesField({
  id,
  name,
  error,
  onSelect,
}: {
  id: string;
  name: string;
  error?: string;
  onSelect: (code: string, name: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [debouncedSearch] = useDebounce(search.trim(), 250);
  const page = useQuery({
    queryKey: runKeys.solutionSpecies(debouncedSearch),
    queryFn: ({ signal }) => speciesAPI.list({ search: debouncedSearch }, { signal }),
    enabled: open,
  });
  const matches = search.trim() === debouncedSearch ? (page.data?.species ?? []) : [];
  const loading = page.isPending || search.trim() !== debouncedSearch;
  return (
    <Field id={id} label="Species or ingredient" error={error}>
      {(props) => (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <Button
              {...props}
              type="button"
              variant="outline"
              className="w-full min-w-0 justify-between font-normal"
            >
              <span className="truncate">{name || 'Choose species or ingredient'}</span>
              <IconChevronDown className="size-4 opacity-50" aria-hidden="true" />
            </Button>
          </PopoverTrigger>
          <PopoverContent
            className="w-(--radix-popover-trigger-width) p-0"
            aria-label="Choose species or ingredient"
          >
            <PickerList
              searchLabel="Search species or ingredients"
              placeholder="Search by name"
              search={{ value: search, onChange: setSearch }}
              emptyLabel={
                loading ? 'Searching…' : page.error ? 'Species unavailable.' : 'No matches.'
              }
              items={matches.map((row) => ({ id: row.code, label: row.name, note: row.code }))}
              onSelect={(code) => {
                const row = matches.find((item) => item.code === code);
                if (row) {
                  onSelect(row.code, row.name);
                  setOpen(false);
                }
              }}
            />
          </PopoverContent>
        </Popover>
      )}
    </Field>
  );
}

export function SolutionLineFields({
  line,
  solutions,
  index,
  onChange,
  onRemove,
  errorAt,
}: {
  line: ReturnType<typeof lineDraft>;
  solutions: readonly StockSolution[];
  index: number;
  onChange: (value: ReturnType<typeof lineDraft>) => void;
  onRemove: () => void;
  errorAt: ErrorAt;
}) {
  const id = `solution-line-${index}`;
  const field = bindFields(id, line, onChange, errorAt);
  const stock = line.kind === 'solution';
  const volumeFraction = VOLUME_FRACTION_UNITS.includes(line.unit);
  return (
    <fieldset className="grid min-w-0 gap-3 rounded-md border p-3">
      <legend className="px-1 text-sm font-medium">Line {index + 1}</legend>
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectField
          {...field('kind', 'Kind')}
          onChange={(value) => {
            const kind = value === 'solution' ? 'solution' : 'species';
            onChange({
              ...line,
              kind,
              unit: kind === 'solution' && !volumeFraction ? '' : line.unit,
            });
          }}
        >
          <SelectItem value="species">Species or ingredient</SelectItem>
          <SelectItem value="solution">Stock solution</SelectItem>
        </SelectField>
        {stock ? (
          <SelectField
            {...field('solution_id', 'Stock solution')}
            placeholder={
              line.unresolvedStock
                ? `Choose a replacement for ${line.unresolvedStock}`
                : 'Choose stock solution'
            }
          >
            {solutions.map((solution) => (
              <SelectItem key={solution.id} value={solution.id}>
                {solution.declaration.name}
              </SelectItem>
            ))}
          </SelectField>
        ) : (
          <SpeciesField
            id={`${id}-species`}
            name={line.speciesName}
            error={errorAt('species')}
            onSelect={(species, speciesName) => onChange({ ...line, species, speciesName })}
          />
        )}
        <NumberField {...field('value', 'Value')} />
        <SelectField {...field('unit', 'Unit')} placeholder="Choose unit">
          {UNIT_GROUPS.filter(({ units }) => !stock || units === VOLUME_FRACTION_UNITS).map(
            ({ label, units }) => (
              <Group key={label}>
                <GroupLabel className="px-2 py-1 text-xs text-muted-foreground">{label}</GroupLabel>
                {units.map((unit) => (
                  <SelectItem key={unit} value={unit}>
                    {unit}
                  </SelectItem>
                ))}
              </Group>
            )
          )}
        </SelectField>
      </div>
      {!stock && (
        <SelectField
          {...field('used_by_cells', 'Used by cells')}
          onChange={(value) =>
            onChange({
              ...line,
              used_by_cells: value === 'yes' || value === 'no' ? value : 'default',
            })
          }
        >
          <SelectItem value="default">Catalog default</SelectItem>
          <SelectItem value="yes">Yes</SelectItem>
          <SelectItem value="no">No</SelectItem>
        </SelectField>
      )}
      {!stock && volumeFraction && (
        <DensityFields
          id={`${id}-density`}
          label="Ingredient density (g/L)"
          sourceLabel="Ingredient density source"
          density={line.density}
          errorAt={errorAt}
          required
          onChange={(density) => onChange({ ...line, density })}
        />
      )}
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="justify-self-start"
        onClick={onRemove}
      >
        Remove line
      </Button>
    </fieldset>
  );
}
