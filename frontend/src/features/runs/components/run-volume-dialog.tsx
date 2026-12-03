'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { toast } from 'sonner';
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
import { type MetricListItem, metricsAPI } from '@/lib/api/endpoints/metrics';
import {
  type DeclaredVolume,
  runVolumesAPI,
  type VolumeDeclaration,
  type VolumeReceipt,
} from '@/lib/api/endpoints/run-volumes';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { commandRefusal, VOLUME_DENIED } from '../lib/run-write';

// Radix Select refuses an empty value, so this names no source.
const NO_SOURCE = '__none__';
const PAGE_LIMIT = 200;

type Source = VolumeDeclaration['source'];
type Reading = NonNullable<VolumeDeclaration['reading']>;
type DensityForm = 'series' | 'value' | 'constant';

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

async function listVolumeMetrics(signal: AbortSignal): Promise<MetricListItem[]> {
  const metrics: MetricListItem[] = [];
  for (;;) {
    const page = await metricsAPI.list(
      { limit: PAGE_LIMIT, offset: metrics.length, include_unreviewed: true },
      { signal }
    );
    metrics.push(...page.metrics);
    if (page.metrics.length === 0 || metrics.length >= page.total) return metrics;
  }
}

interface RunVolumeDialogProps {
  runId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function RunVolumeDialog({ runId, open, onOpenChange }: RunVolumeDialogProps) {
  const { scopeKey } = useCurrentUser();
  const declared = useQuery({
    queryKey: runKeys.volumeSource(scopeKey, runId),
    queryFn: ({ signal }) => runVolumesAPI.get(runId, { signal }),
    enabled: open,
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Volume source</DialogTitle>
          <DialogDescription className="sr-only">
            Declare where this run&apos;s working volume comes from.
          </DialogDescription>
        </DialogHeader>
        {declared.error ? (
          <p className="text-sm text-destructive">{getApiErrorMessage(declared.error)}</p>
        ) : declared.data ? (
          <RunVolumeForm
            runId={runId}
            declared={declared.data.volume_source}
            onClose={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function text(value: number | undefined) {
  return value === undefined ? '' : String(value);
}

function MetricSelect({
  id,
  label,
  value,
  metrics,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  metrics: readonly MetricListItem[];
  onChange: (value: string) => void;
}) {
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {metrics.map((metric) => (
            <SelectItem key={metric.id} value={metric.id}>
              {metric.display_name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function NumberField({
  id,
  label,
  value,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="decimal"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

function RunVolumeForm({
  runId,
  declared,
  onClose,
}: {
  runId: string;
  declared: DeclaredVolume | null;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<VolumeReceipt>({
    invalidate: [runKeys.volumeSource(scopeKey, runId), runKeys.detail(scopeKey, runId)],
    refusal: commandRefusal(VOLUME_DENIED),
  });
  const metrics = useQuery({
    queryKey: runKeys.volumeMetrics(scopeKey),
    queryFn: ({ signal }) => listVolumeMetrics(signal),
    staleTime: 5 * 60 * 1000,
  });
  const density = declared?.density ?? null;
  const [source, setSource] = useState<Source | typeof NO_SOURCE>(declared?.source ?? NO_SOURCE);
  const [metricId, setMetricId] = useState(declared?.metric.id ?? '');
  const [reading, setReading] = useState<Reading>(declared?.reading ?? 'ungassed_volume');
  const [tared, setTared] = useState(declared?.broth_mass_tared ?? false);
  const [form, setForm] = useState<DensityForm>(density?.form ?? 'constant');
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
  const [error, setError] = useState<string | null>(null);

  const byKind = (kind: string) =>
    (metrics.data ?? []).filter((metric) => metric.quantity_kind === kind);
  const weighed = source === 'weight_over_density';

  function densityDeclaration(): VolumeDeclaration['density'] | string {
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

  function send(): Promise<VolumeReceipt | null> | string {
    if (source === NO_SOURCE) {
      return command.run(commandSignature('run.volume_source.remove', [runId]), (key) =>
        runVolumesAPI.remove(runId, key)
      );
    }
    if (!metricId) return 'Choose a metric.';
    const body: VolumeDeclaration = { source, metric_id: metricId };
    if (source === 'measured') body.reading = reading;
    if (weighed) {
      const declaredDensity = densityDeclaration();
      if (typeof declaredDensity === 'string') return declaredDensity;
      body.broth_mass_tared = tared;
      body.density = declaredDensity;
    }
    return command.run(commandSignature('run.volume_source.declare', [runId, body]), (key) =>
      runVolumesAPI.declare(runId, body, key)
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
            onChange={setMetricId}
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
        {weighed && (
          <>
            <div className="flex items-center gap-2">
              <Checkbox
                id="run-volume-tared"
                checked={tared}
                onCheckedChange={(checked) => setTared(checked === true)}
              />
              <Label htmlFor="run-volume-tared">Broth mass is tared</Label>
            </div>
            <div className="grid gap-2">
              <Label htmlFor="run-volume-density-form">Density</Label>
              <Select value={form} onValueChange={(value) => setForm(value as DensityForm)}>
                <SelectTrigger id="run-volume-density-form" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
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
                onChange={setDensityMetricId}
              />
            ) : (
              <NumberField
                id="run-volume-density"
                label="Density (g/L)"
                value={gramsPerLitre}
                onChange={setGramsPerLitre}
              />
            )}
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
          <p className="text-sm text-destructive">{getApiErrorMessage(metrics.error)}</p>
        ) : null}
        {(error ?? command.error) && (
          <p className="text-sm text-destructive">{error ?? command.error}</p>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={command.busy}>
          Cancel
        </Button>
        <Button onClick={save} disabled={command.busy}>
          Save
        </Button>
      </DialogFooter>
    </>
  );
}
