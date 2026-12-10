import { IconDeviceFloppy } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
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
import { useUnitCatalogue } from '@/hooks/use-unit-symbols';
import type { MetricListItem } from '@/lib/api/endpoints/metrics';
import {
  type AssayResultCreateRequest,
  assayResultsAPI,
  type SampleRead,
} from '@/lib/api/endpoints/samples';
import { getApiErrorMessage } from '@/lib/error-utils';
import { runKeys } from '@/lib/run-query-keys';
import { formatUnitSymbol } from '@/lib/units';
import type { DataRevision, Quality } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { useSampleCommand } from '../hooks/use-sample-command';
import { AssayCorrectionDialog } from './assay-correction-dialog';

const QUALITY_OPTIONS: Quality[] = ['good', 'suspect', 'bad'];

interface AssayEntryFormProps {
  runId: string;
  existingSamples: SampleRead[];
  onCreated: (dataRevision: DataRevision) => void | Promise<void>;
  onDuplicate?: () => void;
}

function DuplicateAssayCorrection({
  runId,
  resultId,
  sampleCode,
  onCorrected,
}: {
  runId: string;
  resultId: string;
  sampleCode: string;
  onCorrected: (revision: DataRevision) => void;
}) {
  const { scopeKey, principal } = useCurrentUser();
  const canCorrect = permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist');
  const result = useQuery({
    queryKey: runKeys.assayResult(scopeKey, runId, resultId),
    queryFn: () => assayResultsAPI.listRun(runId, { result_id: resultId, limit: 1 }),
    enabled: canCorrect,
    select: ({ assay_results }) => assay_results[0] ?? null,
  });
  if (!canCorrect) return null;
  if (result.error) return <LoadError error={result.error} onRetry={() => void result.refetch()} />;
  if (result.isPending) return null;
  if (!result.data) return <p className="text-sm">The existing result is no longer available.</p>;
  return (
    <AssayCorrectionDialog
      runId={runId}
      target={{ result: result.data, sampleCode }}
      canCorrect
      triggerLabel="Correct"
      onCorrected={onCorrected}
    />
  );
}

export function AssayEntryForm({
  runId,
  existingSamples,
  onCreated,
  onDuplicate,
}: AssayEntryFormProps) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<{ resultId: string; sampleCode: string } | null>(null);
  // A sample created here stays known after its assay fails, so the retry does not recreate it.
  const createdSampleIds = useRef(new Map<string, string>());

  const [sampleCode, setSampleCode] = useState('');
  const [sampleTime, setSampleTime] = useState('');
  const [sampleVolume, setSampleVolume] = useState('');
  const [analyte, setAnalyte] = useState<MetricListItem | null>(null);
  // null follows the chosen analyte's canonical unit; a string is the scientist's own pick.
  const [chosenUnitSymbol, setChosenUnitSymbol] = useState<string | null>(null);
  const [value, setValue] = useState('');
  const [method, setMethod] = useState('');
  const [preparation, setPreparation] = useState('');
  const [dilutionFactor, setDilutionFactor] = useState('');
  const [note, setNote] = useState('');
  const [quality, setQuality] = useState<Quality>('good');

  const command = useSampleCommand(runId, {
    onDuplicate: (resultId) => {
      setDuplicate({ resultId, sampleCode: sampleCode.trim() });
      onDuplicate?.();
    },
  });

  const { symbols: unitSymbols, error: unitsError, refetch: retryUnits } = useUnitCatalogue();
  const unitOptions = [...unitSymbols.values()].sort((a, b) => a.localeCompare(b));
  const canonicalUnitSymbol = analyte?.default_unit_id
    ? unitSymbols.get(analyte.default_unit_id)
    : undefined;
  const unitSymbol = chosenUnitSymbol ?? canonicalUnitSymbol ?? '';

  function chooseAnalyte(metric: MetricListItem) {
    setDuplicate(null);
    setAnalyte(metric);
    setChosenUnitSymbol(null);
  }

  function resetValueFields() {
    setValue('');
    setNote('');
  }

  function knownSampleId(code: string): string | undefined {
    return (
      existingSamples.find((sample) => sample.sample_code === code)?.id ??
      createdSampleIds.current.get(code)
    );
  }

  async function resolveSampleId(volumeMl: number | undefined): Promise<string | null> {
    const trimmedCode = sampleCode.trim();
    const existing = knownSampleId(trimmedCode);
    if (existing) return existing;

    const receipt = await command.createSample({
      sample_code: trimmedCode,
      sample_time_hours: Number(sampleTime),
      time_source: 'manual',
      source_type: 'manual',
      ...(volumeMl !== undefined && { volume_ml: volumeMl }),
    });
    if (!receipt) return null;
    if (receipt.result.kind !== 'sample') {
      setError('The sample could not be confirmed.');
      return null;
    }
    createdSampleIds.current.set(trimmedCode, receipt.result.id);
    setSampleVolume((current) => (current === sampleVolume ? '' : current));
    return receipt.result.id;
  }

  function submit(addRepeat = false) {
    setMessage(null);
    if (!addRepeat) setDuplicate(null);
    if (!sampleCode.trim()) {
      setError('Sample code is required.');
      return;
    }
    const numericTime = Number(sampleTime);
    if (sampleTime.trim() === '' || !Number.isFinite(numericTime)) {
      setError('Sample time (hours) must be a number.');
      return;
    }
    let volumeMl: number | undefined;
    if (sampleVolume.trim() !== '') {
      volumeMl = Number(sampleVolume);
      if (!Number.isFinite(volumeMl) || volumeMl <= 0) {
        setError('Sample volume must be a positive number.');
        return;
      }
      if (knownSampleId(sampleCode.trim())) {
        setError("Use Correct sample to change an existing sample's withdrawal volume.");
        return;
      }
    }
    if (!analyte) {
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
      measurement_type_code: analyte.code,
      unit_symbol: unitSymbol,
      value_numeric: numericValue,
      quality,
      ...(addRepeat && { add_repeat: true }),
    };
    if (method.trim()) payload.method = method.trim();
    if (preparation.trim()) payload.preparation = preparation.trim();
    if (numericDilution !== undefined) payload.dilution_factor = numericDilution;
    if (note.trim()) payload.note = note.trim();

    setSubmitting(true);
    setError(null);
    resolveSampleId(volumeMl)
      .then((sampleId) => (sampleId ? command.createAssayResult(sampleId, payload) : null))
      .then((receipt) => {
        if (!receipt) return;
        setDuplicate(null);
        resetValueFields();
        setMessage('Assay result saved.');
        return onCreated(receipt.result.data_revision);
      })
      .catch((failure: unknown) => setError(getApiErrorMessage(failure)))
      .finally(() => setSubmitting(false));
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
              onChange={(event) => {
                setDuplicate(null);
                setSampleCode(event.target.value);
              }}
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
            <Label htmlFor="assay-sample-volume">Sample volume (mL, optional)</Label>
            <Input
              id="assay-sample-volume"
              type="number"
              value={sampleVolume}
              onChange={(event) => setSampleVolume(event.target.value)}
              placeholder="e.g. 5"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-analyte">Analyte</Label>
            <MetricPicker
              id="assay-analyte"
              label={analyte?.display_name}
              placeholder="e.g. Glucose"
              selectedIds={analyte ? [analyte.id] : []}
              onSelect={chooseAnalyte}
            />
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
            {unitsError != null && <LoadError error={unitsError} onRetry={retryUnits} />}
          </div>
          <div className="space-y-2">
            <Label htmlFor="assay-quality">Quality</Label>
            <Select value={quality} onValueChange={(next) => setQuality(next as Quality)}>
              <SelectTrigger id="assay-quality" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {QUALITY_OPTIONS.map((option) => (
                  <SelectItem key={option} value={option}>
                    <span className="capitalize">{option}</span>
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
              onChange={(event) => {
                setDuplicate(null);
                setMethod(event.target.value);
              }}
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

        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={() => submit()} disabled={submitting}>
            <IconDeviceFloppy className="mr-2 size-4" />
            Save assay result
          </Button>
          {(error ?? command.error) && (
            <p role="alert" className="text-sm text-destructive">
              {error ?? command.error}
            </p>
          )}
          {duplicate && (
            <>
              <Button variant="outline" onClick={() => submit(true)} disabled={submitting}>
                Add a repeat
              </Button>
              <DuplicateAssayCorrection
                runId={runId}
                resultId={duplicate.resultId}
                sampleCode={duplicate.sampleCode}
                onCorrected={(revision) => {
                  setDuplicate(null);
                  command.reset();
                  resetValueFields();
                  void onCreated(revision);
                }}
              />
            </>
          )}
          {message && <p className="text-sm text-muted-foreground">{message}</p>}
        </div>
      </CardContent>
    </Card>
  );
}
