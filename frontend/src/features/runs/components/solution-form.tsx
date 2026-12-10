import { useQuery } from '@tanstack/react-query';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { DialogFooter } from '@/components/ui/dialog';
import { SelectItem } from '@/components/ui/select';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type DeclaredSolution,
  runSolutionsAPI,
  type SolutionDeclaration,
} from '@/lib/api/endpoints/run-solutions';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal, SOLUTIONS_DENIED } from '../lib/run-write';
import {
  bindFields,
  listAllMetrics,
  MetricSelect,
  NumberField,
  readFieldRefusal,
  SelectField,
  statedNumber,
  TextField,
  text,
} from './declaration-fields';
import { SolutionAdditions } from './solution-additions';
import {
  DensityFields,
  densityDraft,
  lineDeclarationDraft,
  lineDraft,
  MASS_UNITS,
  SolutionLineFields,
  type StockSolution,
} from './solution-line-fields';

const NO_CHANNEL = '__none__';
const MASS_RATE_KINDS = ['vessel_mass_feed_rate', 'broth_mass_feed_rate'];
const VOLUME_RATE_KINDS = ['vessel_volume_feed_rate', 'broth_volume_feed_rate'];
const CHANNEL_KINDS = [
  'cumulative_mass_delivered',
  'cumulative_volume_delivered',
  'bottle_mass',
  ...MASS_RATE_KINDS,
  ...VOLUME_RATE_KINDS,
];
const rateBasis = z.enum(['vessel', 'current_volume', 'initial_volume'], {
  error: 'Choose a rate basis.',
});
const density = z.object({
  form: z.literal('constant'),
  g_per_l: statedNumber('Enter a density in g/L.'),
  source: z.string().trim().min(1, 'Enter the density source.'),
});
const strength = {
  value: statedNumber('Enter a value.'),
  unit: z.string().min(1, 'Choose a unit.'),
};
const declaration = z.object({
  name: z.string().trim().min(1, 'Enter a name.'),
  lot: z
    .string()
    .trim()
    .transform((lot) => lot || undefined),
  channel_metric_id: z.string().optional(),
  rate_basis: rateBasis.optional(),
  density: density.optional(),
  bottle: z
    .object({
      resolution_g: statedNumber('Enter the scale resolution in grams.'),
      change_hours: z
        .string()
        .transform((value) => (value.trim() ? value.split(',') : []))
        .pipe(z.array(statedNumber('Enter comma-separated elapsed hours.')).max(500)),
    })
    .optional(),
  lines: z
    .array(
      z.discriminatedUnion('kind', [
        z.object({
          ...strength,
          kind: z.literal('species'),
          species: z.string().min(1, 'Choose a species or ingredient.'),
          density: density.optional(),
          used_by_cells: z.enum(['yes', 'no']).optional(),
        }),
        z.object({
          ...strength,
          kind: z.literal('solution'),
          solution_id: z.string().min(1, 'Choose a stock solution.'),
        }),
      ])
    )
    .max(100),
});

function draftFrom(solution?: SolutionDeclaration, unresolvedStocks?: ReadonlyMap<string, string>) {
  return {
    name: solution?.name ?? '',
    lot: solution?.lot ?? '',
    channel_metric_id: solution?.channel_metric_id ?? NO_CHANNEL,
    rate_basis: solution?.rate_basis ?? '',
    density: densityDraft(solution?.density),
    resolution_g: text(solution?.bottle?.resolution_g),
    change_hours: solution?.bottle?.change_hours?.join(', ') ?? '',
    lines:
      solution?.lines.map((line) =>
        lineDraft(
          line,
          line.kind === 'solution' ? unresolvedStocks?.get(line.solution_id) : undefined
        )
      ) ?? [],
  };
}

export function SolutionForm({
  runId,
  existing,
  solutions,
  onClose,
  copy,
}: {
  runId: string;
  existing: DeclaredSolution | null;
  solutions: readonly StockSolution[];
  onClose: () => void;
  copy?: {
    declaration: SolutionDeclaration;
    unresolvedStocks: ReadonlyMap<string, string>;
    onSaved: (id: string, declaration: SolutionDeclaration) => void;
  };
}) {
  const { scopeKey } = useCurrentUser();
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(() =>
    draftFrom(copy?.declaration ?? existing?.declaration, copy?.unresolvedStocks)
  );
  const [savedChannel] = useState(existing?.declaration.channel_metric_id);
  const [additionBusy, setAdditionBusy] = useState(false);
  const [error, setError] = useState<{ field: string; message: string } | null>(null);
  const metrics = useQuery({
    queryKey: runKeys.volumeMetrics(scopeKey),
    queryFn: ({ signal }) => listAllMetrics(signal),
    staleTime: 5 * 60 * 1000,
  });
  const command = useReceiptCommand({
    invalidate: [runKeys.solutions(scopeKey, runId), runKeys.detail(scopeKey, runId)],
    refusal: (failure) => {
      const detail = readFieldRefusal(failure, 'solution_invalid');
      if (!detail) return commandRefusal(SOLUTIONS_DENIED)(failure);
      setError(detail);
      return { error: '' };
    },
  });

  const channels = (metrics.data ?? []).filter((metric) =>
    CHANNEL_KINDS.some((kind) => kind === metric.quantity_kind)
  );
  const channelKind = channels.find(
    (metric) => metric.id === draft.channel_metric_id
  )?.quantity_kind;
  const bottle = channelKind === 'bottle_mass';
  const massRate = MASS_RATE_KINDS.some((kind) => kind === channelKind);
  const volumeRate = VOLUME_RATE_KINDS.some((kind) => kind === channelKind);
  const rateChannel = massRate || volumeRate;
  const perLiter =
    channelKind === 'broth_mass_feed_rate' || channelKind === 'broth_volume_feed_rate';
  const massChannel = bottle || massRate || channelKind === 'cumulative_mass_delivered';
  const volumeChannel = volumeRate || channelKind === 'cumulative_volume_delivered';
  const densityRequired = draft.lines.some(
    ({ unit }) => unit && (MASS_UNITS.includes(unit) ? volumeChannel : massChannel)
  );
  const hasDensity =
    densityRequired || Boolean(draft.density.g_per_l.trim() || draft.density.source.trim());
  const stocks = solutions.filter(({ id }) => id !== existing?.id);
  const hasAdditions = Boolean(existing?.additions.length);
  const busy = command.busy || additionBusy;
  const errorAt = (...fields: string[]) =>
    error && fields.includes(error.field) ? error.message : undefined;

  useEffect(() => {
    if (error && !command.busy)
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error, command.busy]);

  const field = bindFields('solution', draft, update, errorAt);

  function update(patch: Partial<typeof draft>) {
    setDraft((current) => ({ ...current, ...patch }));
    setError(null);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const parsed = declaration.safeParse({
      name: draft.name,
      lot: draft.lot,
      channel_metric_id:
        draft.channel_metric_id === NO_CHANNEL ? undefined : draft.channel_metric_id,
      rate_basis: rateChannel ? draft.rate_basis : undefined,
      density: hasDensity ? draft.density : undefined,
      bottle: bottle
        ? { resolution_g: draft.resolution_g, change_hours: draft.change_hours }
        : undefined,
      lines: draft.lines.map(lineDeclarationDraft),
    });
    if (!parsed.success) {
      const [issue] = parsed.error.issues;
      const field = issue.path
        .map((part, index) =>
          typeof part === 'number' ? `[${part}]` : `${index > 0 ? '.' : ''}${String(part)}`
        )
        .join('');
      setError({
        field: field.startsWith('bottle.change_hours') ? 'bottle.change_hours' : field,
        message: issue.message,
      });
      return;
    }
    setError(null);
    const body: SolutionDeclaration = parsed.data;
    const receipt = existing
      ? await command.run(
          commandSignature('run.solution.replace', [runId, existing.id, body]),
          (key) => runSolutionsAPI.replace(runId, existing.id, body, key)
        )
      : await command.run(commandSignature('run.solution.declare', [runId, body]), (key) =>
          runSolutionsAPI.declare(runId, body, key)
        );
    if (!receipt) return;
    if (!copy) onClose();
    else if (receipt.result.kind === 'run_solution') copy.onSaved(receipt.result.id, body);
  }

  return (
    <div className="grid gap-4">
      {metrics.error && <LoadError error={metrics.error} onRetry={() => void metrics.refetch()} />}
      <form ref={form} onSubmit={(event) => void save(event)} noValidate className="grid gap-4">
        <fieldset className="grid min-w-0 gap-4" disabled={busy}>
          <TextField {...field('name', 'Name')} autoFocus required maxLength={200} />
          <MetricSelect
            {...field('channel_metric_id', 'Delivery channel')}
            onChange={(channel_metric_id) => update({ channel_metric_id, rate_basis: '' })}
            id="solution-channel"
            metrics={channels}
            noneValue={NO_CHANNEL}
            disabled={hasAdditions}
            description={
              hasAdditions ? 'Remove the stated additions to name a channel.' : undefined
            }
          />
          {rateChannel && (
            <SelectField
              {...field('rate_basis', 'Rate basis')}
              placeholder="Choose a rate basis"
              required
            >
              {perLiter ? (
                <>
                  <SelectItem value="current_volume">Per liter of current broth volume</SelectItem>
                  <SelectItem value="initial_volume">Per liter of initial broth volume</SelectItem>
                </>
              ) : (
                <SelectItem value="vessel">Whole vessel</SelectItem>
              )}
            </SelectField>
          )}
          {bottle && (
            <div className="grid gap-3 sm:grid-cols-2">
              <NumberField
                {...field(
                  'resolution_g',
                  'Scale resolution (g)',
                  errorAt('bottle', 'bottle.resolution_g')
                )}
                required
              />
              <TextField
                {...field(
                  'change_hours',
                  'Bottle changes (elapsed h)',
                  errorAt('bottle.change_hours')
                )}
                placeholder="Comma-separated hours"
              />
            </div>
          )}
          <DensityFields
            id="solution-density"
            density={draft.density}
            errorAt={errorAt}
            required={hasDensity}
            onChange={(next) => update({ density: next })}
          />
          <TextField {...field('lot', 'Lot')} maxLength={200} />
          <section className="grid gap-3" aria-labelledby="solution-composition">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 id="solution-composition" className="text-sm font-medium">
                Composition
              </h3>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={draft.lines.length >= 100}
                onClick={() => update({ lines: [...draft.lines, lineDraft()] })}
              >
                Add line
              </Button>
            </div>
            {errorAt('lines') && (
              <p role="alert" className="text-sm text-destructive">
                {errorAt('lines')}
              </p>
            )}
            {draft.lines.map((line, index) => (
              <SolutionLineFields
                key={line.key}
                line={line}
                solutions={stocks}
                index={index}
                errorAt={(field) => errorAt(`lines[${index}].${field}`)}
                onChange={(next) =>
                  update({ lines: draft.lines.map((row) => (row.key === next.key ? next : row)) })
                }
                onRemove={() =>
                  update({ lines: draft.lines.filter((row) => row.key !== line.key) })
                }
              />
            ))}
          </section>
          {existing && !savedChannel && draft.channel_metric_id === NO_CHANNEL && (
            <SolutionAdditions runId={runId} solution={existing} onBusyChange={setAdditionBusy} />
          )}
          {command.error && (
            <p role="alert" className="text-sm text-destructive">
              {command.error}
            </p>
          )}
        </fieldset>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={busy || (draft.channel_metric_id !== NO_CHANNEL && !metrics.data)}
          >
            Save
          </Button>
        </DialogFooter>
      </form>
    </div>
  );
}
