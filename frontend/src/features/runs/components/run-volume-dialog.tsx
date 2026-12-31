import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  runVolumesAPI,
  type VolumeDeclaration,
  type VolumeReceipt,
  type VolumeSourceRead,
} from '@/lib/api/endpoints/run-volumes';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { runKeys } from '@/lib/run-query-keys';
import { toast } from '@/lib/toast';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal, VOLUME_DENIED } from '../lib/run-write';
import {
  listAllMetrics,
  MetricSelect,
  NumberField,
  SelectField,
  TextField,
  text,
} from './declaration-fields';

// Radix Select refuses an empty value, so this names no source.
const NO_SOURCE = '__none__';

type Source = VolumeDeclaration['source'];
type Reading = NonNullable<VolumeDeclaration['reading']>;
type DensityForm = 'series' | 'value' | 'constant';
type GasAndEvaporation = NonNullable<VolumeDeclaration['gas_and_evaporation']>;
type EvaporationForm = NonNullable<VolumeDeclaration['evaporation']>['form'];

const SOURCES: readonly { value: Source; label: string }[] = [
  { value: 'measured', label: 'Measured volume' },
  { value: 'weight_over_density', label: 'Broth mass over density' },
  { value: 'controller', label: 'Controller volume' },
  { value: 'reconstructed', label: 'Reconstructed volume' },
];
const READINGS: readonly { value: Reading; label: string }[] = [
  { value: 'ungassed_volume', label: 'Ungassed volume' },
  { value: 'gassed_level', label: 'Gassed level' },
];
const DENSITY_FORMS: readonly { value: DensityForm; label: string }[] = [
  { value: 'series', label: 'Density channel' },
  { value: 'value', label: 'Measured value' },
  { value: 'constant', label: 'Declared constant' },
];

interface RunVolumeDialogProps {
  runId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function RunVolumeDialog({ runId, open, onOpenChange }: RunVolumeDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Volume source</DialogTitle>
          <DialogDescription className="sr-only">
            Declare where this run&apos;s working volume comes from.
          </DialogDescription>
        </DialogHeader>
        {open && <RunVolumeEditor key={runId} runId={runId} onClose={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function RunVolumeEditor({ runId, onClose }: { runId: string; onClose: () => void }) {
  const { scopeKey } = useCurrentUser();
  const declaration = useQuery({
    queryKey: runKeys.volumeSource(scopeKey, runId),
    queryFn: ({ signal }) => runVolumesAPI.get(runId, { signal }),
    refetchOnMount: 'always',
  });
  if (declaration.isFetchedAfterMount && declaration.error) {
    return <LoadError error={declaration.error} onRetry={() => void declaration.refetch()} />;
  }
  if (declaration.isFetchedAfterMount && declaration.data) {
    return <RunVolumeForm initial={declaration.data} onClose={onClose} />;
  }
  return <output className="text-sm text-muted-foreground">Loading volume source…</output>;
}

function RunVolumeForm({ initial, onClose }: { initial: VolumeSourceRead; onClose: () => void }) {
  const [{ run_id: runId, volume_source: declared, data_revision: revision }] = useState(initial);
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<VolumeReceipt>({
    invalidate: [runKeys.volumeSource(scopeKey, runId), runKeys.detail(scopeKey, runId)],
    refusal: (failure) =>
      isAPIError(failure) && failure.status === 412
        ? {
            error: 'The run changed. Reopen this dialog to review the current volume source.',
            conflict: true,
          }
        : commandRefusal(VOLUME_DENIED)(failure),
  });
  const metrics = useQuery({
    queryKey: runKeys.volumeMetrics(scopeKey),
    queryFn: ({ signal }) => listAllMetrics(signal),
    staleTime: 5 * 60 * 1000,
  });
  const density = declared?.density ?? null;
  const evaporation = declared?.evaporation;
  const [source, setSource] = useState<Source | typeof NO_SOURCE>(declared?.source ?? NO_SOURCE);
  const [metricId, setMetricId] = useState(declared?.metric.id ?? '');
  const [reading, setReading] = useState<Reading>(declared?.reading ?? 'ungassed_volume');
  const [liquidFraction, setLiquidFraction] = useState(
    text(declared?.liquid_fraction ?? undefined)
  );
  const [tared, setTared] = useState(declared?.broth_mass_tared ?? false);
  const [form, setForm] = useState<DensityForm | typeof NO_SOURCE>(density?.form ?? NO_SOURCE);
  const [densityMetricId, setDensityMetricId] = useState(
    density?.form === 'series' ? density.metric_id : ''
  );
  const [gramsPerLitre, setGramsPerLitre] = useState(
    text(density && density.form !== 'series' ? density.g_per_l : undefined)
  );
  const [startHours, setStartHours] = useState(
    text(density?.form === 'value' ? density.start_hours : undefined)
  );
  const [endHours, setEndHours] = useState(
    text(density?.form === 'value' ? density.end_hours : undefined)
  );
  const [densitySource, setDensitySource] = useState(
    density?.form === 'constant' ? density.source : ''
  );
  const [gasAndEvaporation, setGasAndEvaporation] = useState<GasAndEvaporation | ''>(
    declared?.gas_and_evaporation ?? ''
  );
  const [evaporationForm, setEvaporationForm] = useState<EvaporationForm | typeof NO_SOURCE>(
    evaporation?.form ?? NO_SOURCE
  );
  const [evaporationMetricId, setEvaporationMetricId] = useState(
    evaporation?.form === 'series' ? evaporation.metric_id : ''
  );
  const [evaporationRate, setEvaporationRate] = useState(
    text(evaporation?.form === 'constant' ? evaporation.g_per_h : undefined)
  );
  const [evaporationSource, setEvaporationSource] = useState(
    evaporation?.form === 'constant' ? evaporation.source : ''
  );
  const [error, setError] = useState<string | null>(null);

  const byKind = (kind: string) =>
    (metrics.data ?? []).filter((metric) => metric.quantity_kind === kind);
  const weighed = source === 'weight_over_density';
  const rebuilt = source === 'reconstructed';
  const allowsInputs = source !== NO_SOURCE && source !== 'controller';

  function densityDeclaration(): VolumeDeclaration['density'] | string {
    if (form === NO_SOURCE) return undefined;
    if (form === 'series') {
      return densityMetricId ? { form, metric_id: densityMetricId } : 'Choose a density metric.';
    }
    const g_per_l = Number(gramsPerLitre);
    if (gramsPerLitre.trim() === '' || !Number.isFinite(g_per_l)) return 'Enter a density in g/L.';
    if (form === 'constant') return { form, g_per_l, source: densitySource };
    const start_hours = Number(startHours);
    const end_hours = Number(endHours);
    if ([startHours, endHours].some((hours) => hours.trim() === '')) return 'Enter both times.';
    if (!Number.isFinite(start_hours) || !Number.isFinite(end_hours)) return 'Enter both times.';
    return { form, g_per_l, start_hours, end_hours };
  }

  function evaporationDeclaration(): VolumeDeclaration['evaporation'] | string {
    if (evaporationForm === NO_SOURCE) return undefined;
    if (evaporationForm === 'series') {
      return evaporationMetricId
        ? { form: 'series', metric_id: evaporationMetricId }
        : 'Choose an evaporation metric.';
    }
    const rate = Number(evaporationRate);
    if (evaporationRate.trim() === '' || !Number.isFinite(rate) || rate < 0) {
      return 'Enter a nonnegative evaporation rate in g/h.';
    }
    if (!evaporationSource.trim()) return 'Enter a source for the evaporation rate.';
    return { form: 'constant', g_per_h: rate, source: evaporationSource.trim() };
  }

  function send(): Promise<VolumeReceipt | null> | string {
    if (source === NO_SOURCE) {
      return command.run(commandSignature('run.volume_source.remove', [runId, revision]), (key) =>
        runVolumesAPI.remove(runId, revision, key)
      );
    }
    if (!metricId) return 'Choose a metric.';
    const body: VolumeDeclaration = { source, metric_id: metricId };
    if (liquidFraction.trim()) {
      const fraction = Number(liquidFraction);
      if (!(fraction > 0 && fraction <= 1)) return 'Enter a liquid fraction above 0 and at most 1.';
      body.liquid_fraction = fraction;
    }
    if (source === 'measured') body.reading = reading;
    if (weighed) body.broth_mass_tared = tared;
    if (rebuilt) {
      if (!gasAndEvaporation) return 'Choose whether gas exchange and evaporation are counted.';
      body.gas_and_evaporation = gasAndEvaporation;
    }
    if (allowsInputs) {
      const declaredEvaporation = evaporationDeclaration();
      if (typeof declaredEvaporation === 'string') return declaredEvaporation;
      if (declaredEvaporation) body.evaporation = declaredEvaporation;
      const declaredDensity = densityDeclaration();
      if (typeof declaredDensity === 'string') return declaredDensity;
      if (declaredDensity) body.density = declaredDensity;
    }
    return command.run(
      commandSignature('run.volume_source.declare', [runId, body, revision]),
      (key) => runVolumesAPI.declare(runId, body, revision, key)
    );
  }

  function save() {
    const sent = send();
    if (typeof sent === 'string') {
      setError(sent);
      return;
    }
    setError(null);
    sent
      .then((receipt) => {
        if (receipt) onClose();
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  return (
    <>
      <div className="grid gap-4">
        <div className="grid gap-2">
          <Label htmlFor="run-volume-source">Source</Label>
          <Select
            value={source}
            onValueChange={(value) => {
              setSource(value as Source | typeof NO_SOURCE);
              setMetricId('');
              if (value === 'weight_over_density' && form === NO_SOURCE) setForm('constant');
            }}
          >
            <SelectTrigger id="run-volume-source" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NO_SOURCE}>None</SelectItem>
              {SOURCES.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {source !== NO_SOURCE && (
          <MetricSelect
            id="run-volume-metric"
            label={weighed ? 'Broth mass' : 'Volume'}
            value={metricId}
            metrics={byKind(weighed ? 'vessel_mass' : 'volume')}
            savedMetric={metrics.isSuccess ? declared?.metric : undefined}
            onChange={setMetricId}
          />
        )}
        {source !== NO_SOURCE && (
          <NumberField
            id="run-volume-liquid-fraction"
            label="Liquid fraction (optional)"
            value={liquidFraction}
            onChange={setLiquidFraction}
          />
        )}
        {source === 'measured' && (
          <div className="grid gap-2">
            <Label htmlFor="run-volume-reading">Reading</Label>
            <Select value={reading} onValueChange={(value) => setReading(value as Reading)}>
              <SelectTrigger id="run-volume-reading" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {READINGS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {rebuilt && (
          <SelectField
            id="run-volume-gas"
            label="Gas exchange and evaporation"
            placeholder="Choose accounting status"
            value={gasAndEvaporation}
            onChange={(value) => setGasAndEvaporation(value as GasAndEvaporation)}
          >
            <SelectItem value="counted">Counted</SelectItem>
            <SelectItem value="not_counted">Not counted</SelectItem>
          </SelectField>
        )}
        {allowsInputs && (
          <>
            <SelectField
              id="run-volume-evaporation-form"
              label="Evaporation"
              value={evaporationForm}
              onChange={(value) => setEvaporationForm(value as EvaporationForm | typeof NO_SOURCE)}
            >
              <SelectItem value={NO_SOURCE}>None declared</SelectItem>
              <SelectItem value="series">Cumulative mass channel</SelectItem>
              <SelectItem value="constant">Constant rate</SelectItem>
            </SelectField>
            {evaporationForm === 'series' && (
              <MetricSelect
                id="run-volume-evaporation-metric"
                label="Evaporation metric"
                value={evaporationMetricId}
                metrics={byKind('cumulative_amount_removed')}
                onChange={setEvaporationMetricId}
              />
            )}
            {evaporationForm === 'constant' && (
              <div className="grid gap-4 sm:grid-cols-2">
                <NumberField
                  id="run-volume-evaporation-rate"
                  label="Evaporation rate (g/h)"
                  value={evaporationRate}
                  onChange={setEvaporationRate}
                />
                <TextField
                  id="run-volume-evaporation-source"
                  label="Evaporation source"
                  value={evaporationSource}
                  maxLength={500}
                  onChange={setEvaporationSource}
                />
              </div>
            )}
          </>
        )}
        {weighed && (
          <div className="flex items-center gap-2">
            <Checkbox
              id="run-volume-tared"
              checked={tared}
              onCheckedChange={(checked) => setTared(checked === true)}
            />
            <Label htmlFor="run-volume-tared">Broth mass is tared</Label>
          </div>
        )}
        {allowsInputs && (
          <>
            <div className="grid gap-2">
              <Label htmlFor="run-volume-density-form">Density</Label>
              <Select
                value={form}
                onValueChange={(value) => setForm(value as DensityForm | typeof NO_SOURCE)}
              >
                <SelectTrigger id="run-volume-density-form" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {!weighed && (
                    <SelectItem value={NO_SOURCE}>
                      {rebuilt ? 'Use run broth density' : 'None declared'}
                    </SelectItem>
                  )}
                  {DENSITY_FORMS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {form === 'series' ? (
              <MetricSelect
                id="run-volume-density-metric"
                label="Density metric"
                value={densityMetricId}
                metrics={byKind('density')}
                savedMetric={metrics.isSuccess ? declared?.density_metric : undefined}
                onChange={setDensityMetricId}
              />
            ) : form !== NO_SOURCE ? (
              <NumberField
                id="run-volume-density"
                label="Density (g/L)"
                value={gramsPerLitre}
                onChange={setGramsPerLitre}
              />
            ) : null}
            {form === 'value' && (
              <div className="grid grid-cols-2 gap-4">
                <NumberField
                  id="run-volume-density-start"
                  label="From (h)"
                  value={startHours}
                  onChange={setStartHours}
                />
                <NumberField
                  id="run-volume-density-end"
                  label="To (h)"
                  value={endHours}
                  onChange={setEndHours}
                />
              </div>
            )}
            {form === 'constant' && (
              <div className="grid gap-2">
                <Label htmlFor="run-volume-density-source">Density source</Label>
                <Input
                  id="run-volume-density-source"
                  value={densitySource}
                  maxLength={500}
                  onChange={(event) => setDensitySource(event.target.value)}
                />
              </div>
            )}
          </>
        )}
        {metrics.error ? (
          <LoadError error={metrics.error} onRetry={() => void metrics.refetch()} />
        ) : null}
        {(error ?? command.error) && (
          <p role="alert" className="text-sm text-destructive">
            {error ?? command.error}
          </p>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={command.busy}>
          Cancel
        </Button>
        <Button onClick={save} disabled={command.busy || command.conflict}>
          Save
        </Button>
      </DialogFooter>
    </>
  );
}
