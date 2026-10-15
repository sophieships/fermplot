'use client';

import { IconDeviceFloppy } from '@tabler/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import {
  type AssayResultCreateRequest,
  assayResultsAPI,
  type SampleRead,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { MetricListItem } from '@/lib/validation/metrics.schema';
import { useUnitCatalogue } from '../hooks/use-unit-symbols';

const QUALITY_OPTIONS: Quality[] = ['good', 'suspect', 'bad'];
const METRICS_PAGE_LIMIT = 200;

interface AssayEntryFormProps {
  runId: string;
  existingSamples: SampleRead[];
  onCreated: (dataRevision: DataRevision) => void | Promise<void>;
}

export function AssayEntryForm({ runId, existingSamples, onCreated }: AssayEntryFormProps) {
  const [analytes, setAnalytes] = useState<MetricListItem[] | null>(null);
  const [analytesError, setAnalytesError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [sampleCode, setSampleCode] = useState('');
  const [sampleTime, setSampleTime] = useState('');
  const [analyteCode, setAnalyteCode] = useState('');
  // null follows the chosen analyte's canonical unit; a string is the scientist's own pick.
  const [chosenUnitSymbol, setChosenUnitSymbol] = useState<string | null>(null);
  const [value, setValue] = useState('');
  const [method, setMethod] = useState('');
  const [preparation, setPreparation] = useState('');
  const [dilutionFactor, setDilutionFactor] = useState('');
  const [note, setNote] = useState('');
  const [quality, setQuality] = useState<Quality>('good');

  const loadAnalytes = useCallback(async () => {
    try {
      setAnalytesError(null);
      const response = await metricsAPI.list({ limit: METRICS_PAGE_LIMIT });
      // No is_timeseries filter: the catalogue flags offline analytes such as OD600 and
      // glucose as time-series, so filtering on it leaves nothing to choose.
      const active = response.metrics
        .filter((metric) => metric.is_active)
        .sort((a, b) => a.display_name.localeCompare(b.display_name));
      setAnalytes(active);
    } catch (err) {
      logError(err, { operation: 'loadAnalytes' });
      setAnalytesError(getApiErrorMessage(err));
    }
  }, []);

  useEffect(() => {
    void loadAnalytes();
  }, [loadAnalytes]);

  const { symbols: unitSymbols, error: unitsError, refetch: retryUnits } = useUnitCatalogue();
  const unitOptions = [...unitSymbols.values()].sort((a, b) => a.localeCompare(b));
  const analyte = analytes?.find((entry) => entry.code === analyteCode);
  const canonicalUnitSymbol = analyte?.default_unit_id
    ? unitSymbols.get(analyte.default_unit_id)
    : undefined;
  const unitSymbol = chosenUnitSymbol ?? canonicalUnitSymbol ?? '';

  function chooseAnalyte(code: string) {
    setAnalyteCode(code);
    setChosenUnitSymbol(null);
  }

  function resetValueFields() {
    setValue('');
    setNote('');
  }

  async function resolveSampleId(): Promise<string> {
    const trimmedCode = sampleCode.trim();
    const existing = existingSamples.find((sample) => sample.sample_code === trimmedCode);
    if (existing) return existing.id;

    const created = await samplesAPI.create(runId, {
      sample_code: trimmedCode,
      sample_time_hours: Number(sampleTime),
      time_source: 'manual',
      source_type: 'manual',
    });
    return created.id;
  }

  async function submit() {
    setMessage(null);
    if (!sampleCode.trim()) {
      setError('Sample code is required.');
      return;
    }
    const numericTime = Number(sampleTime);
    if (sampleTime.trim() === '' || !Number.isFinite(numericTime)) {
      setError('Sample time (hours) must be a number.');
      return;
    }
    if (!analyteCode) {
      setError('Select an analyte.');
      return;
    }
    if (!unitSymbol) {
      setError('Select a unit.');
      return;
    }
    const numericValue = Number(value);
    if (value.trim() === '' || !Number.isFinite(numericValue)) {
      setError('Value must be a number.');
      return;
    }
    let numericDilution: number | undefined;
    if (dilutionFactor.trim() !== '') {
      numericDilution = Number(dilutionFactor);
      if (!Number.isFinite(numericDilution) || numericDilution <= 0) {
        setError('Dilution factor must be a positive number.');
        return;
      }
    }

    const payload: AssayResultCreateRequest = {
      measurement_type_code: analyteCode,
      unit_symbol: unitSymbol,
      value_numeric: numericValue,
      quality,
    };
    if (method.trim()) payload.method = method.trim();
    if (preparation.trim()) payload.preparation = preparation.trim();
    if (numericDilution !== undefined) payload.dilution_factor = numericDilution;
    if (note.trim()) payload.note = note.trim();

    try {
      setSubmitting(true);
      setError(null);
      const sampleId = await resolveSampleId();
      const created = await assayResultsAPI.create(sampleId, payload);
      resetValueFields();
      setMessage('Assay result saved.');
      await onCreated(created.data_revision);
    } catch (err) {
      logError(err, { runId, operation: 'submitAssay' });
      setError(getApiErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Add assay result</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="space-y-2">
            <Label htmlFor="assay-sample-code">Sample code</Label>
            <Input
              id="assay-sample-code"
              value={sampleCode}
              onChange={(event) => setSampleCode(event.target.value)}
              placeholder="e.g. S-001"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-sample-time">Sample time (h)</Label>
            <Input
              id="assay-sample-time"
              type="number"
              value={sampleTime}
              onChange={(event) => setSampleTime(event.target.value)}
              placeholder="e.g. 24"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-analyte">Analyte</Label>
            <Select value={analyteCode} onValueChange={chooseAnalyte}>
              <SelectTrigger id="assay-analyte" className="w-full">
                <SelectValue placeholder="e.g. Glucose" />
              </SelectTrigger>
              <SelectContent>
                {(analytes ?? []).map((analyte) => (
                  <SelectItem key={analyte.code} value={analyte.code}>
                    {analyte.display_name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {analytesError && <p className="text-sm text-destructive">{analytesError}</p>}
            {!analytesError && analytes?.length === 0 && (
              <p className="text-sm text-muted-foreground">
                No active metrics. Add one on the Metrics page.
              </p>
            )}
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-value">Value</Label>
            <Input
              id="assay-value"
              type="number"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              placeholder="e.g. 12.4"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-unit">Unit</Label>
            <Select value={unitSymbol} onValueChange={setChosenUnitSymbol}>
              <SelectTrigger id="assay-unit" className="w-full">
                <SelectValue placeholder="e.g. g/L" />
              </SelectTrigger>
              <SelectContent>
                {unitOptions.map((symbol) => (
                  <SelectItem key={symbol} value={symbol}>
                    {formatUnitSymbol(symbol)}
                    {symbol === canonicalUnitSymbol && ' (canonical)'}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {unitsError != null && (
              <p className="text-sm text-destructive">
                Units did not load: {getApiErrorMessage(unitsError)}{' '}
                <button type="button" className="underline" onClick={retryUnits}>
                  Retry
                </button>
              </p>
            )}
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-quality">Quality</Label>
            <Select value={quality} onValueChange={(next) => setQuality(next as Quality)}>
              <SelectTrigger id="assay-quality" className="w-full capitalize">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {QUALITY_OPTIONS.map((option) => (
                  <SelectItem key={option} value={option} className="capitalize">
                    {option}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-method">Method (optional)</Label>
            <Input
              id="assay-method"
              placeholder="e.g. HPLC"
              value={method}
              onChange={(event) => setMethod(event.target.value)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-preparation">Preparation (optional)</Label>
            <Input
              id="assay-preparation"
              placeholder="e.g. 1:10 in buffer"
              value={preparation}
              onChange={(event) => setPreparation(event.target.value)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-dilution">Dilution factor (optional)</Label>
            <Input
              id="assay-dilution"
              type="number"
              value={dilutionFactor}
              onChange={(event) => setDilutionFactor(event.target.value)}
              placeholder="e.g. 10"
            />
          </div>
          <div className="space-y-2 sm:col-span-2 lg:col-span-3">
            <Label htmlFor="assay-note">Deviation note (optional)</Label>
            <Input
              id="assay-note"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="e.g. Sample thawed twice before assay"
            />
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Button onClick={submit} disabled={submitting}>
            <IconDeviceFloppy className="mr-2 size-4" />
            Save assay result
          </Button>
          {error && <p className="text-sm text-destructive">{error}</p>}
          {message && <p className="text-sm text-muted-foreground">{message}</p>}
        </div>
      </CardContent>
    </Card>
  );
}
