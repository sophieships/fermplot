'use client';

import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo, useRef, useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useExperiment } from '@/features/experiments/hooks/use-experiment';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { logError } from '@/lib/error-utils';
import { UuidSchema } from '@/lib/validation/common.schema';
import { SCREENING_MAX_FILE_BYTES, SCREENING_MAX_ROWS } from '@/lib/validation/screening.schema';
import { ScreeningBatchStatus } from './components/screening-batch-status';
import { ScreeningMappingForm } from './components/screening-mapping-form';
import { ScreeningPreviewReview } from './components/screening-preview-review';
import { useScreeningMetrics, useScreeningUnits } from './hooks/use-screening-catalog';
import { useScreeningImport } from './hooks/use-screening-import';
import { buildMapping, EMPTY_MAPPING_DRAFT, type MappingDraft } from './lib/mapping-draft';
import { previewFailureMessage } from './lib/screening-import';
import { readScreeningCsv, type ScreeningFileRead } from './lib/screening-file';

const BATCH_PARAM = 'batch';

function batchFromUrl(params: URLSearchParams): string | null {
  const value = params.get(BATCH_PARAM);
  return value && UuidSchema.safeParse(value).success ? value : null;
}

export default function ScreeningImportView({ experimentId }: { experimentId: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const capabilities = useSessionCapabilities();
  const experiment = useExperiment(experimentId);
  const [draft, setDraft] = useState<MappingDraft>(EMPTY_MAPPING_DRAFT);
  const [file, setFile] = useState<File | null>(null);
  const [reading, setReading] = useState<{ file: File; read: ScreeningFileRead } | null>(null);
  const selectionGeneration = useRef(0);
  const read = reading?.file === file ? reading.read : null;
  const [localError, setLocalError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const importer = useScreeningImport(experimentId, {
    onDenied: useCallback(() => setDenied(true), []),
  });
  const metrics = useScreeningMetrics('', true);
  const units = useScreeningUnits(true);
  const metricNames = useMemo(
    () =>
      Object.fromEntries(
        (metrics.data?.metrics ?? []).map((metric) => [
          metric.id,
          `${metric.display_name} (${metric.code})`,
        ])
      ),
    [metrics.data]
  );
  const unitNames = useMemo(
    () =>
      Object.fromEntries((units.data ?? []).map((unit) => [unit.id, `${unit.symbol} · ${unit.name}`])),
    [units.data]
  );

  const batchId = batchFromUrl(new URLSearchParams(searchParams.toString())) ??
    (importer.preview?.state !== 'previewed' ? importer.preview?.batch_id : null);
  const mayPreview = capabilities.can('screening.imports.preview');
  const mayCommit = capabilities.can('screening.imports.commit');
  const mayRead = capabilities.can('screening.imports.read');

  async function chooseFile(next: File | null) {
    const generation = ++selectionGeneration.current;
    setFile(next);
    setReading(null);
    setLocalError(null);
    importer.discardPreview();
    if (next === null) return;
    if (next.size > SCREENING_MAX_FILE_BYTES) {
      setLocalError('This file is over the 16 MiB screening import limit.');
      return;
    }
    try {
      const parsed = readScreeningCsv(await next.text());
      if (generation === selectionGeneration.current) setReading({ file: next, read: parsed });
    } catch (error) {
      if (generation !== selectionGeneration.current) return;
      logError(error, { operation: 'readScreeningCsv' });
      setLocalError('This file could not be read as text. Export it as UTF-8 CSV.');
    }
  }

  async function submitPreview() {
    const built = buildMapping(draft);
    if (!built.ok) {
      setLocalError(built.message);
      return;
    }
    if (file === null || reading?.file !== file) {
      setLocalError('Choose the plate file to preview.');
      return;
    }
    setLocalError(null);
    const preview = await importer.runPreview({ file, mapping: built.mapping });
    if (preview?.batch_id && preview.state !== 'previewed') showBatch(preview.batch_id);
  }

  function showBatch(id: string) {
    const params = new URLSearchParams(searchParams.toString());
    params.set(BATCH_PARAM, id);
    router.replace(`${pathname}?${params.toString()}`);
  }

  async function commit() {
    if (!capabilities.can('screening.imports.commit')) return;
    const batch = await importer.commit();
    if (batch !== null) showBatch(batch.id);
  }

  if (denied || !mayRead) {
    return (
      <PageContainer>
        <PageHeader title="Screening import" />
        <Alert variant="info">
          <AlertDescription data-testid="screening-unavailable">
            Screening imports are not available in this workspace. Existing study records remain
            readable.
            {importer.failure && !importer.preview && (
              <p data-testid="screening-preview-failure">{previewFailureMessage(importer.failure)}</p>
            )}
          </AlertDescription>
        </Alert>
      </PageContainer>
    );
  }

  return (
    <PageContainer>
      <PageHeader
        title="Screening import"
        description={
          <>
            Import a reviewed plate file into{' '}
            <Link
              href={`/experiments/${encodeURIComponent(experimentId)}`}
              className="text-primary underline underline-offset-4"
            >
              {experiment.data?.name ?? 'this study'}
            </Link>
            . A file names at most {SCREENING_MAX_ROWS.toLocaleString('en-GB')} rows and is
            committed all at once or not at all.
          </>
        }
      />
      <div className="space-y-8">
        {batchId && <ScreeningBatchStatus batchId={batchId} experimentId={experimentId} />}
        {!importer.preview && !batchId && (
          <section aria-labelledby="screening-compose-heading" className="space-y-5">
            <h2 id="screening-compose-heading" className="text-sm font-medium">
              The file and what it declares
            </h2>
            <ScreeningMappingForm
              draft={draft}
              file={file}
              read={read}
              disabled={!mayPreview || importer.busy}
              onDraftChange={setDraft}
              onFileChange={(next) => void chooseFile(next)}
            />
            {!mayPreview && (
              <Alert variant="info">
                <AlertDescription>
                  You can read this study&apos;s imports but not create one.
                </AlertDescription>
              </Alert>
            )}
            {localError && (
              <Alert variant="error">
                <AlertDescription data-testid="screening-local-error">{localError}</AlertDescription>
              </Alert>
            )}
            {importer.failure && (
              <Alert variant="error">
                <AlertDescription data-testid="screening-preview-failure">
                  {previewFailureMessage(importer.failure)}
                </AlertDescription>
              </Alert>
            )}
            <Button
              type="button"
              disabled={!mayPreview || importer.busy || (file !== null && reading?.file !== file)}
              onClick={() => void submitPreview()}
              data-testid="screening-preview-submit"
            >
              Preview this file
            </Button>
          </section>
        )}
        {importer.preview && !batchId && (
          <ScreeningPreviewReview
            preview={importer.preview}
            draft={draft}
            read={read}
            metricNames={metricNames}
            unitNames={unitNames}
            commitUnavailable={mayCommit ? null : 'Committing screening imports is unavailable in this workspace.'}
            busy={importer.busy}
            replaying={importer.pending !== null}
            failure={importer.failure}
            onCommit={() => void commit()}
            onDiscard={() => {
              importer.discardPreview();
              setFile(null);
              ++selectionGeneration.current;
              setReading(null);
            }}
          />
        )}
      </div>
    </PageContainer>
  );
}
