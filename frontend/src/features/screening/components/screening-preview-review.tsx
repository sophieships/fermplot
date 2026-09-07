'use client';

import { useEffect, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  SCREENING_REPORTED_PROBLEMS,
  type ScreeningPreview,
} from '@/lib/validation/screening.schema';
import {
  commitBlock,
  commitBlockMessage,
  SCREENING_MODE_LABEL,
  type ScreeningFailure,
} from '../lib/screening-import';
import { alignsWithServer, cellOf, type ScreeningFileRead } from '../lib/screening-file';
import { canonicalWell } from '../lib/screening-plate';
import type { MappingDraft } from '../lib/mapping-draft';
import { MappingReview } from './screening-mapping-form';
import { AssayPlateReview, CulturePlateReview, type AssayWellRow } from './plate-review';

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd className="font-mono text-sm tabular-nums">{value}</dd>
    </div>
  );
}

function ProblemTable({ preview }: { preview: ScreeningPreview }) {
  const hidden = preview.problem_total - preview.problems.length;
  return (
    <section aria-labelledby="screening-problems-heading" className="space-y-2">
      <h3 id="screening-problems-heading" className="text-sm font-medium">
        Problems
      </h3>
      <p className="text-sm" data-testid="problem-total">
        <span className="font-mono tabular-nums">
          {preview.problem_total.toLocaleString('en-GB')}
        </span>{' '}
        {preview.problem_total === 1 ? 'problem' : 'problems'} in this file.{' '}
        {hidden > 0
          ? `The first ${SCREENING_REPORTED_PROBLEMS} are listed; ${hidden.toLocaleString('en-GB')} more are not.`
          : 'All of them are listed.'}
      </p>
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full min-w-[36rem] text-sm">
          <thead>
            <tr className="border-b text-left">
              <th scope="col" className="px-3 py-2 font-medium">
                Row
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Column
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Code
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                What the parser found
              </th>
            </tr>
          </thead>
          <tbody>
            {preview.problems.map((problem, index) => (
              <tr key={`${problem.code}-${problem.row}-${problem.column}-${index}`} className="border-b last:border-b-0">
                <td className="px-3 py-2 font-mono text-xs tabular-nums">{problem.row ?? '—'}</td>
                <td className="px-3 py-2 font-mono text-xs">{problem.column ?? '—'}</td>
                <td className="px-3 py-2 font-mono text-xs">{problem.code}</td>
                <td className="px-3 py-2">{problem.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function assayRows(read: ScreeningFileRead): AssayWellRow[] {
  return read.records.map((record) => ({
    line: record.line,
    plate_key: cellOf(read, record, 'assay_plate_key'),
    well: canonicalWell(cellOf(read, record, 'well')) ?? cellOf(read, record, 'well'),
    sample: cellOf(read, record, 'sample_id'),
    replicate: cellOf(read, record, 'technical_replicate_id'),
  }));
}

export function ScreeningPreviewReview({
  preview,
  draft,
  read,
  metricNames,
  unitNames,
  commitUnavailable,
  busy,
  replaying,
  failure,
  onCommit,
  onDiscard,
}: {
  preview: ScreeningPreview;
  draft: MappingDraft;
  read: ScreeningFileRead | null;
  metricNames: Record<string, string>;
  unitNames: Record<string, string>;
  commitUnavailable: string | null;
  busy: boolean;
  replaying: boolean;
  failure: ScreeningFailure | null;
  onCommit: () => void;
  onDiscard: () => void;
}) {
  const [, setClock] = useState(0);
  useEffect(() => {
    if (preview.expires_at === null) return;
    const timer = setTimeout(() => setClock((clock) => clock + 1), Math.max(0, Date.parse(preview.expires_at) - Date.now()));
    return () => clearTimeout(timer);
  }, [preview.expires_at]);
  const block = commitBlock(preview, Date.now());
  const aligned = read !== null && alignsWithServer(read, preview);
  return (
    <div className="space-y-6" data-testid="screening-preview">
      <section aria-labelledby="screening-preview-heading" className="space-y-3">
        <h2 id="screening-preview-heading" className="text-sm font-medium">
          Preview
        </h2>
        {preview.state === 'previewed' && <p className="text-muted-foreground text-sm">
          Nothing has been written. A preview retains the file and reports everything that
          blocks a commit; the commit itself is all or nothing.
        </p>}
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Fact label="Mode" value={SCREENING_MODE_LABEL[preview.mode]} />
          <Fact label="Plate format" value={`${preview.plate_format} wells`} />
          <Fact label="Importable rows" value={preview.row_count.toLocaleString('en-GB')} />
          <Fact
            label="Mapped metric columns"
            value={preview.mapped_metric_count.toLocaleString('en-GB')}
          />
          <Fact label="File digest" value={preview.file_sha256.slice(0, 12)} />
          <Fact label="Manifest digest" value={preview.manifest_digest.slice(0, 12)} />
          <Fact label="Parser" value={preview.parser_version} />
          <Fact
            label="Preview expires"
            value={preview.expires_at ? new Date(preview.expires_at).toISOString() : '—'}
          />
        </dl>
      </section>

      <MappingReview draft={draft} metricNames={metricNames} unitNames={unitNames} />

      {preview.problem_total > 0 && <ProblemTable preview={preview} />}

      {preview.mode === 'culture_endpoint:v1' ? (
        <CulturePlateReview format={preview.plate_format} cells={preview.plate} />
      ) : aligned && read ? (
        <AssayPlateReview format={preview.plate_format} rows={assayRows(read)} />
      ) : null}

      {preview.mode === 'sample_assay:v1' && !aligned && (
        <p className="text-muted-foreground text-sm" data-testid="assay-plate-unavailable">
          The per-well lineage is shown once the file has no problems and this reading of it
          agrees with the parser&apos;s. Until then the problem list is the only account of the
          file.
        </p>
      )}

      {failure && (
        <Alert variant={failure.kind === 'uncertain' ? 'warning' : 'error'}>
          <AlertDescription>
            {failure.kind === 'rejected'
              ? failure.message
              : failure.kind === 'stale'
                ? `The study changed since this preview${failure.currentRevision ? ` (it is now at revision ${failure.currentRevision})` : ''}. Preview the file again against the study as it stands.`
                : failure.kind === 'busy'
                  ? 'Another command is running on this study. Retry in a moment.'
                  : failure.kind === 'denied'
                    ? 'You can no longer import into this study.'
                    : 'The commit may or may not have been admitted. Send the same commit again: the key it carries makes a repeat harmless.'}
          </AlertDescription>
        </Alert>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          disabled={commitUnavailable !== null || busy || (block !== null && !replaying)}
          title={commitUnavailable ?? undefined}
          aria-describedby={commitUnavailable ? 'commit-unavailable' : undefined}
          onClick={onCommit}
          data-testid="screening-commit"
        >
          {replaying ? 'Send the same commit again' : 'Commit this import'}
        </Button>
        <Button type="button" variant="outline" disabled={busy || replaying} onClick={onDiscard}>
          Choose another file
        </Button>
        {commitUnavailable && <p id="commit-unavailable" role="status" className="text-sm">{commitUnavailable}</p>}
        {block && !replaying && (
          <p className="text-sm" role="status" data-testid="commit-block">
            {commitBlockMessage(block)}
          </p>
        )}
      </div>
    </div>
  );
}
