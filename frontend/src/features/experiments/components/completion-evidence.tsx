'use client';

import {
  COMPLETION_PIN_PAGE_SIZE,
  type CompletionScalarPinPage,
  type CompletionSnapshotDetail,
} from '@/lib/validation/experiment-actions.schema';
import type { PreparedStudy } from '@/lib/validation/prepared-study.schema';
import { Button } from '@/components/ui/button';
import { frozenMatrixSelection } from '../hooks/use-study-results';
import { INCOMPLETE_REASON_LABELS } from '../lib/completion-display';
import { CompletionMatrixExport } from './results-export';
import { MatrixTable, TotalsSummary } from './results-matrix';

function ScalarPins({
  page,
  matrix,
  disabled,
  onOffsetChange,
}: {
  page: CompletionScalarPinPage;
  matrix: PreparedStudy;
  disabled: boolean;
  onOffsetChange: (offset: number) => void;
}) {
  const runNames = new Map(matrix.rows.map((row) => [row.id, row.name]));
  const responseLabels = new Map(matrix.responses.map((response) => [response.id, response.label]));
  const shown = page.offset + page.pins.length;
  return (
    <section aria-label="Scalar evidence pins" className="min-w-0 space-y-2">
      <h3 className="text-sm font-medium">Scalar evidence pins</h3>
      <p className="text-muted-foreground text-xs">
        {page.total === 0
          ? 'No response result had a published execution to pin at completion.'
          : `Each pin names the exact execution, result and input manifest this milestone froze. Showing ${page.offset + 1}–${shown} of ${page.total}.`}
      </p>
      {page.pins.length > 0 && (
        <div className="max-w-full overflow-x-auto rounded-md border">
          <table className="w-full text-left text-xs">
            <caption className="sr-only">Scalar executions pinned at completion</caption>
            <thead>
              <tr>
                {['Run', 'Response', 'Spec version', 'Execution', 'Result', 'Input manifest'].map(
                  (heading) => (
                    <th key={heading} className="border-b p-2 font-medium">
                      {heading}
                    </th>
                  )
                )}
              </tr>
            </thead>
            <tbody>
              {page.pins.map((pin) => (
                <tr key={`${pin.run_id}:${pin.response_id}`}>
                  <td className="border-b p-2 align-top">
                    {runNames.get(pin.run_id) ?? pin.run_id}
                  </td>
                  <td className="border-b p-2 align-top">
                    {responseLabels.get(pin.response_id) ?? pin.response_id}
                  </td>
                  <td className="border-b p-2 align-top font-mono break-all">
                    {pin.spec_version_id}
                  </td>
                  <td className="border-b p-2 align-top font-mono break-all">
                    {pin.analysis_run_id}
                  </td>
                  <td className="border-b p-2 align-top font-mono break-all">
                    {pin.analysis_result_id}
                  </td>
                  <td className="border-b p-2 align-top font-mono break-all">
                    {pin.input_manifest_id}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(page.total > COMPLETION_PIN_PAGE_SIZE || page.offset > 0) && (
        <nav aria-label="Scalar evidence pin pages" className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={disabled || page.offset === 0}
            onClick={() => onOffsetChange(page.offset - COMPLETION_PIN_PAGE_SIZE)}
          >
            Previous pins
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={disabled || shown >= page.total}
            onClick={() => onOffsetChange(page.offset + COMPLETION_PIN_PAGE_SIZE)}
          >
            Next pins
          </Button>
        </nav>
      )}
    </section>
  );
}

export function CompletionResponseEvidence({
  snapshot,
  pinsLoading,
  onPinOffsetChange,
  onDenied,
}: {
  snapshot: CompletionSnapshotDetail;
  pinsLoading: boolean;
  onPinOffsetChange: (offset: number) => void;
  onDenied: () => void;
}) {
  const manifest = snapshot.response_manifest;
  return (
    <section aria-label="Response evidence frozen at completion" className="min-w-0 space-y-3">
      <h3 className="text-sm font-medium">Response evidence frozen at completion</h3>
      {manifest.schema_version === 1 ? (
        <p className="text-sm">
          Responses were unavailable when this study was completed. This milestone froze no response
          matrix and no scalar evidence.
        </p>
      ) : (
        <>
          <p className="text-sm">
            {manifest.incomplete_reasons.length === 0
              ? 'Every frozen response result was complete and current at completion.'
              : 'The person completing this study acknowledged incomplete response evidence:'}
          </p>
          {manifest.incomplete_reasons.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm">
              {manifest.incomplete_reasons.map((code) => (
                <li key={code}>{INCOMPLETE_REASON_LABELS[code]}</li>
              ))}
            </ul>
          )}
          <TotalsSummary study={manifest.matrix} />
          <MatrixTable
            study={manifest.matrix}
            selection={frozenMatrixSelection(manifest.matrix)}
            label="Response results frozen at completion"
          />
          <ScalarPins
            page={snapshot.scalar_pins}
            matrix={manifest.matrix}
            disabled={pinsLoading}
            onOffsetChange={onPinOffsetChange}
          />
        </>
      )}
      <CompletionMatrixExport
        experimentId={snapshot.experiment_id}
        snapshotId={snapshot.id}
        prepared={manifest.schema_version === 2}
        onDenied={onDenied}
      />
    </section>
  );
}
