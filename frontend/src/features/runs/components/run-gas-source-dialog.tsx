import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useId, useRef, useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { SelectItem } from '@/components/ui/select';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { useUnitCatalogue } from '@/hooks/use-unit-symbols';
import type { MetricListItem } from '@/lib/api/endpoints/metrics';
import { type GasInput, type GasSourceDeclaration, runGasAPI } from '@/lib/api/endpoints/run-gas';
import { type RunDetail, type RunReceipt, runsAPI } from '@/lib/api/endpoints/runs';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { DIAGNOSTIC_QUALITY_PARAM } from '@/lib/run-data-query';
import { gasSeriesQuery } from '@/lib/run-gas';
import { runKeys } from '@/lib/run-query-keys';
import { acquisitionDetailLabel } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal, GAS_SOURCE_DENIED } from '../lib/run-write';
import {
  listAllMetrics,
  NumberField,
  readFieldRefusal,
  SelectField,
  statedNumber,
  TextField,
  text,
} from './declaration-fields';

type Gas = GasSourceDeclaration['gas'];
type Fraction = Gas['lines'][string]['oxygen'];
type Issue = { field: string; message: string };
type Fields = Record<string, string>;
type Channel = { value: string; label: string; metric: MetricListItem };

const NONE = '__none__';
const CONSTANT = '__constant__';
const REQUIRED = 'Choose a value.';
const BASIS = z.enum(['dry', 'wet']);
const INERT = z.enum(['nitrogen', 'argon']);
const NUMBER = statedNumber('Enter a number.');
const INERT_SPECIES = { nitrogen: 'dinitrogen', argon: 'argon' } as const;

function inputValue(input: Fraction | null | undefined) {
  if (!input) return '';
  if ('constant' in input) return CONSTANT;
  const selection = input.acquisition_selection;
  return selection?.policy === 'explicit_per_run:v1'
    ? `${input.metric_id}/${selection.bindings[0]?.acquisition_id}`
    : input.metric_id;
}

function streamFields(
  stream: Gas['outlet'] | Gas['lines'][string] | undefined,
  prefix: string
): Fields {
  if (!stream) return {};
  return Object.fromEntries(
    (['oxygen', 'carbon_dioxide', 'water', 'inert'] as const).flatMap((key) => {
      const given = stream[key];
      const input = given && 'fraction' in given ? given.fraction : given;
      return [
        [`${prefix}.${key}`, inputValue(input)],
        [`${prefix}.${key}.constant`, input && 'constant' in input ? text(input.constant) : ''],
      ];
    })
  );
}

function initialFields(gas: GasSourceDeclaration | null): Fields {
  if (!gas) return {};
  const { lines, outlet } = gas.gas;
  return {
    ...streamFields(outlet, 'outlet'),
    'outlet.fraction_basis': outlet.fraction_basis,
    'outlet.flow': inputValue(outlet.flow?.flow),
    'outlet.flow_basis': outlet.flow?.basis ?? '',
    'outlet.inert_gas': outlet.inert?.gas ?? NONE,
    volume_l: text(gas.volume_l ?? undefined),
    ...Object.assign(
      {},
      ...Object.entries(lines).map(([name, line], index) => ({
        ...streamFields(line, String(index)),
        [`${index}.name`]: name,
        [`${index}.flow`]: inputValue(line.flow),
        [`${index}.flow_basis`]: line.flow_basis,
        [`${index}.fraction_basis`]: line.fraction_basis,
      }))
    ),
  };
}

function declaration(
  runId: string,
  fields: Fields,
  lineIds: readonly number[]
): GasSourceDeclaration | Issue {
  const issues: Issue[] = [];
  const issue = (field: string, message: string) => issues.push({ field, message });
  function basis(field: string) {
    const parsed = BASIS.safeParse(fields[field]);
    if (parsed.success) return parsed.data;
    issue(field, REQUIRED);
    return 'dry' as const;
  }
  function input(field: string): GasInput {
    const [metric_id, acquisition_id] = (fields[field] ?? '').split('/');
    if (!metric_id || metric_id === NONE) issue(field, 'Choose a channel.');
    return {
      metric_id,
      source_kind: 'measurements',
      acquisition_selection: acquisition_id
        ? { policy: 'explicit_per_run:v1', bindings: [{ run_id: runId, acquisition_id }] }
        : { policy: 'unique_eligible_acquisition:v1' },
    };
  }
  function number(field: string, schema: z.ZodType<number>, message: string) {
    const parsed = schema.safeParse(fields[field]);
    if (parsed.success) return parsed.data;
    issue(field, message);
    return 0;
  }
  const given = (field: string) => fields[field] && fields[field] !== NONE;
  const optional = (field: string) => (given(field) ? input(field) : null);
  const fraction = (field: string) =>
    fields[field] === CONSTANT
      ? {
          constant: number(
            `${field}.constant`,
            NUMBER.pipe(z.number().min(0).max(1)),
            'Enter a mole fraction from 0 to 1.'
          ),
        }
      : input(field);

  const outletInert = INERT.safeParse(fields['outlet.inert_gas']);
  const names = new Set<string>();
  const lines = lineIds.map((id): [string, Gas['lines'][string]] => {
    const name = fields[`${id}.name`]?.trim() ?? '';
    if (!name) issue(`${id}.name`, 'Enter a name.');
    else if (names.has(name)) issue(`${id}.name`, 'Use a different inlet name.');
    names.add(name);
    const line = {
      flow: input(`${id}.flow`),
      flow_basis: basis(`${id}.flow_basis`),
      fraction_basis: basis(`${id}.fraction_basis`),
      oxygen: fraction(`${id}.oxygen`),
      carbon_dioxide: fraction(`${id}.carbon_dioxide`),
      water: optional(`${id}.water`),
      inert: outletInert.success ? fraction(`${id}.inert`) : null,
    };
    const sum = [line.oxygen, line.carbon_dioxide, line.inert].reduce(
      (sum, part) => sum + (part && 'constant' in part ? part.constant : 0),
      0
    );
    if (sum > 1)
      issue(`${id}.oxygen.constant`, 'The inlet’s constant mole fractions must sum to at most 1.');
    return [name, line];
  });
  const outlet = {
    fraction_basis: basis('outlet.fraction_basis'),
    oxygen: input('outlet.oxygen'),
    carbon_dioxide: input('outlet.carbon_dioxide'),
    water: optional('outlet.water'),
    flow: given('outlet.flow')
      ? { flow: input('outlet.flow'), basis: basis('outlet.flow_basis') }
      : null,
    inert: outletInert.success ? { gas: outletInert.data, fraction: input('outlet.inert') } : null,
  };
  const volume_l = fields.volume_l?.trim()
    ? number('volume_l', NUMBER.pipe(z.number().positive()), 'Enter a working volume above 0 L.')
    : null;
  return (
    issues[0] ?? {
      gas: { form: 'composition', lines: Object.fromEntries(lines), outlet },
      volume_l,
    }
  );
}

export function RunGasSourceDialog({ run, onClose }: { run: RunDetail; onClose: () => void }) {
  const { scopeKey } = useCurrentUser();
  const source = useQuery({
    queryKey: runKeys.gasSource(scopeKey, run.id),
    queryFn: async ({ signal }) => {
      try {
        return await runGasAPI.getSource(run.id, { signal });
      } catch (error) {
        if (
          isAPIError(error) &&
          error.status === 422 &&
          problemCode(error.body) === 'gas_source_missing'
        )
          return null;
        throw error;
      }
    },
  });
  const series = useQuery({
    ...gasSeriesQuery(scopeKey, run.id, run.data_revision),
    enabled: run.has_gas_source,
  });
  const metrics = useQuery({
    queryKey: runKeys.volumeMetrics(scopeKey),
    queryFn: ({ signal }) => listAllMetrics(signal),
  });
  const channelSelection = {
    rev: run.data_revision,
    max_points: 10,
    quality: DIAGNOSTIC_QUALITY_PARAM,
  };
  const channels = useQuery({
    queryKey: runKeys.data(scopeKey, run.id, channelSelection),
    queryFn: ({ signal }) => runsAPI.getData(run.id, channelSelection, { signal }),
  });
  const units = useUnitCatalogue();
  const error = source.error ?? metrics.error ?? channels.error ?? units.error;

  const options: Channel[] = [];
  for (const metric of metrics.data ?? []) {
    const variables = (channels.data?.variables ?? []).filter(
      (channel) =>
        channel.descriptor.metric_id === metric.id &&
        channel.descriptor.acquisition.source_kind !== 'assay'
    );
    const acquisitions = new Map(variables.map((channel) => [channel.acquisition_id, channel]));
    if (acquisitions.size === 0) continue;
    options.push({ value: metric.id, label: metric.display_name, metric });
    for (const [id, channel] of acquisitions) {
      const label = acquisitionDetailLabel(channel.descriptor.acquisition) ?? id;
      options.push({
        value: `${metric.id}/${id}`,
        label: `${metric.display_name} · ${label}`,
        metric,
      });
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Gas source</DialogTitle>
          <DialogDescription className="sr-only">
            Declare the run’s off-gas inputs.
          </DialogDescription>
        </DialogHeader>
        {error ? (
          <LoadError
            error={error}
            onRetry={() => {
              if (source.error) void source.refetch();
              if (metrics.error) void metrics.refetch();
              if (channels.error) void channels.refetch();
              if (units.error) units.refetch();
            }}
          />
        ) : source.isSuccess && metrics.data && channels.data && !units.loading ? (
          <GasSourceForm
            run={run}
            source={source.data}
            refusal={readFieldRefusal(series.data?.refusal?.error, 'gas_source_invalid')}
            seriesNotice={
              series.error && (
                <LoadError error={series.error} onRetry={() => void series.refetch()} />
              )
            }
            metrics={metrics.data}
            options={options}
            molarFlowUnit={Array.from(units.symbols).find(([, symbol]) => symbol === 'mol/h')?.[0]}
            onClose={onClose}
          />
        ) : (
          <output className="text-sm text-muted-foreground">Loading gas source…</output>
        )}
      </DialogContent>
    </Dialog>
  );
}

function GasSourceForm({
  run,
  source,
  refusal,
  seriesNotice,
  metrics,
  options,
  molarFlowUnit,
  onClose,
}: {
  run: RunDetail;
  source: GasSourceDeclaration | null;
  refusal: Issue | null;
  seriesNotice: ReactNode;
  metrics: readonly MetricListItem[];
  options: readonly Channel[];
  molarFlowUnit?: string;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const id = useId();
  const [fields, setFields] = useState(() => initialFields(source));
  const [lineIds, setLineIds] = useState(() =>
    Array.from(
      { length: Math.max(1, Object.keys(source?.gas.lines ?? {}).length) },
      (_, index) => index
    )
  );
  const nextId = useRef(lineIds.length);
  const [issueOverride, setIssue] = useState<Issue | null>();
  const issue = issueOverride === undefined ? refusal : issueOverride;
  const command = useReceiptCommand<RunReceipt>({
    invalidate: [
      runKeys.gasSource(scopeKey, run.id),
      runKeys.gasSeriesAll(scopeKey, run.id),
      runKeys.detail(scopeKey, run.id),
    ],
    refusal: (failure) => {
      const field = readFieldRefusal(failure, 'gas_source_invalid');
      if (field) {
        setIssue(field);
        return { error: '' };
      }
      return commandRefusal(GAS_SOURCE_DENIED)(failure);
    },
  });

  const backendPath = (field: string) => {
    const [stream, key] = field.split('.');
    return stream === 'outlet'
      ? `gas.outlet.${key}`
      : `gas.lines.${fields[`${stream}.name`]?.trim()}.${key}`;
  };
  const field = (key: string, label: string) => ({
    id: `${id}-${key}`,
    label,
    value: fields[key] ?? '',
    error: issue?.field === key || issue?.field === backendPath(key) ? issue.message : undefined,
    onChange: (value: string) => {
      setFields((current) => ({ ...current, [key]: value }));
      setIssue(null);
    },
  });

  const kind = (value: string) => (
    <SelectItem key={value} value={value}>
      {humanizeCode(value)}
    </SelectItem>
  );
  const basis = (key: string, label: string) => (
    <SelectField {...field(key, label)} placeholder={REQUIRED}>
      {BASIS.options.map(kind)}
    </SelectField>
  );
  const channel = (
    stream: string,
    key: string,
    label: string,
    species: string | null,
    mode?: 'optional' | 'fraction'
  ) => {
    const inlet = stream !== 'outlet';
    const path = `${stream}.${key}`;
    const matching = options.filter(
      ({ metric }) =>
        metric.species === species &&
        (key === 'flow'
          ? molarFlowUnit !== undefined &&
            metric.default_unit_id === molarFlowUnit &&
            (inlet
              ? metric.quantity_kind === 'inlet_gas_flow' ||
                metric.quantity_kind === 'inlet_gas_flow_setpoint'
              : metric.quantity_kind === 'outlet_gas_flow')
          : metric.quantity_kind === (inlet ? 'inlet_gas_fraction' : 'outlet_gas_fraction'))
    );
    const selected = fields[path];
    const unavailable =
      selected &&
      selected !== NONE &&
      selected !== CONSTANT &&
      !matching.some(({ value }) => value === selected);
    const [metricId, acquisitionId] = (selected ?? '').split('/');
    const metricLabel = metrics.find(({ id }) => id === metricId)?.display_name ?? metricId;
    return (
      <div className="grid gap-2">
        <SelectField
          {...field(path, label)}
          placeholder={mode === 'optional' ? 'None' : 'Choose a channel'}
        >
          {mode === 'optional' && <SelectItem value={NONE}>None</SelectItem>}
          {mode === 'fraction' && <SelectItem value={CONSTANT}>Constant mole fraction</SelectItem>}
          {unavailable && (
            <SelectItem value={selected} disabled>
              {[metricLabel, 'Unavailable', acquisitionId].filter(Boolean).join(' · ')}
            </SelectItem>
          )}
          {matching.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.label}
            </SelectItem>
          ))}
        </SelectField>
        {fields[path] === CONSTANT && (
          <NumberField {...field(`${path}.constant`, `${label} mole fraction`)} />
        )}
      </div>
    );
  };

  function save() {
    const body = declaration(run.id, fields, lineIds);
    if ('field' in body) {
      setIssue(body);
      return;
    }
    setIssue(null);
    void command
      .run(commandSignature('run.gas_source.declare', [run.id, body]), (key) =>
        runGasAPI.declare(run.id, body, key)
      )
      .then((receipt) => {
        if (receipt) onClose();
      });
  }

  const inert = INERT.safeParse(fields['outlet.inert_gas']).data;
  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      {seriesNotice}
      <fieldset className="grid gap-3 sm:grid-cols-2" disabled={command.busy}>
        <legend className="mb-2 text-sm font-medium">Outlet</legend>
        {basis('outlet.fraction_basis', 'Outlet fraction basis')}
        {channel('outlet', 'oxygen', 'Outlet oxygen', 'oxygen')}
        {channel('outlet', 'carbon_dioxide', 'Outlet carbon dioxide', 'carbon_dioxide')}
        {channel('outlet', 'water', 'Outlet water', 'water', 'optional')}
        {channel('outlet', 'flow', 'Outlet flow', null, 'optional')}
        {fields['outlet.flow'] &&
          fields['outlet.flow'] !== NONE &&
          basis('outlet.flow_basis', 'Outlet flow basis')}
        <SelectField {...field('outlet.inert_gas', 'Inert gas')} placeholder="None">
          <SelectItem value={NONE}>None</SelectItem>
          {INERT.options.map(kind)}
        </SelectField>
        {inert && channel('outlet', 'inert', 'Outlet inert fraction', INERT_SPECIES[inert])}
      </fieldset>
      {lineIds.map((line, index) => (
        <fieldset
          key={line}
          className="grid gap-3 border-t pt-3 sm:grid-cols-2"
          disabled={command.busy}
        >
          <legend className="pr-2 text-sm font-medium">Inlet {index + 1}</legend>
          <TextField {...field(`${line}.name`, 'Inlet name')} />
          {channel(String(line), 'flow', 'Inlet flow', null)}
          {basis(`${line}.flow_basis`, 'Inlet flow basis')}
          {basis(`${line}.fraction_basis`, 'Inlet fraction basis')}
          {channel(String(line), 'oxygen', 'Inlet oxygen', 'oxygen', 'fraction')}
          {channel(
            String(line),
            'carbon_dioxide',
            'Inlet carbon dioxide',
            'carbon_dioxide',
            'fraction'
          )}
          {channel(String(line), 'water', 'Inlet water', 'water', 'optional')}
          {inert &&
            channel(
              String(line),
              'inert',
              'Inlet inert fraction',
              INERT_SPECIES[inert],
              'fraction'
            )}
          {lineIds.length > 1 && (
            <Button
              type="button"
              variant="outline"
              onClick={() => setLineIds(lineIds.filter((id) => id !== line))}
            >
              Remove inlet {index + 1}
            </Button>
          )}
        </fieldset>
      ))}
      <Button
        type="button"
        variant="outline"
        className="justify-self-start"
        disabled={command.busy}
        onClick={() => {
          const line = nextId.current++;
          setLineIds([...lineIds, line]);
        }}
      >
        Add inlet
      </Button>
      <NumberField {...field('volume_l', 'Fixed working volume (L)')} disabled={command.busy} />
      {command.error && !issue && (
        <p role="alert" className="text-sm text-destructive">
          {command.error}
        </p>
      )}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={command.busy}>
          Cancel
        </Button>
        <Button type="submit" disabled={command.busy}>
          Save
        </Button>
      </DialogFooter>
    </form>
  );
}
