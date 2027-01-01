import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useRef, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { SourceDestination } from '@/components/source-destination';
import { SourceLayout } from '@/components/source-layout';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type DataSourceReceipt,
  dataSourcesAPI,
  type SourceChange,
  type SourceImpact,
} from '@/lib/api/endpoints/data-sources';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { type ChangeReason, toRequiredChangeReasonPayload } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';
import { RUN_DATA_REVISION_CHANNEL } from '@/lib/run-data-revision-sync';
import { humanizeCode } from '@/lib/status';
import { toast } from '@/lib/toast';
import type { DataRevision } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

function announce(scopeKey: string, runId: string, dataRevision: DataRevision) {
  if (typeof BroadcastChannel === 'undefined') return;
  const channel = new BroadcastChannel(RUN_DATA_REVISION_CHANNEL);
  channel.postMessage({ scopeKey, runId, dataRevision });
  channel.close();
}

interface Props {
  runId: string;
  id: string;
  filename: string;
  removed?: boolean;
  events?: boolean;
  failed?: boolean;
  timeseries?: boolean;
  onChanged?: (revision: DataRevision) => void;
}

const sampleFields: Record<string, string> = {
  volume_ml: 'volume (mL)',
  sample_time_hours: 'elapsed time (h)',
  sample_ts_utc: 'timestamp',
};

function Impact({ data }: { data: SourceImpact }) {
  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      <strong>{data.run_name}</strong>
      <div>
        {data.readings} readings · {data.samples} samples · {data.results} assay results
      </div>
      {(data.cleared_samples ?? 0) > 0 && (
        <div>
          Samples staying in the run with fields cleared — {data.cleared_samples}
          {' · '}
          {data.cleared_fields
            ?.map((field) => sampleFields[field] ?? humanizeCode(field))
            .join(', ')}
        </div>
      )}
      {data.empty_metrics.length > 0 && (
        <div>Metrics left empty — {data.empty_metrics.join(', ')}</div>
      )}
      {data.origin_before !== data.origin_after && (
        <div>
          Time zero changes from {formatTimestamp(data.origin_before, 'unset')} to{' '}
          {formatTimestamp(data.origin_after, 'unset')}
        </div>
      )}
      <div>
        {data.events} events from this file · {data.pins} reading pins stay with the run
      </div>
      <div>
        Saved with this file — {data.corrections} corrected entries · {data.exclusions} quality
        marks · {data.notes} deviation notes
      </div>
      <div>
        {data.mappings} manual column mappings · {data.alignments} clock alignments
      </div>
      {data.gas_bindings.length > 0 && (
        <div>
          Check {data.gas_bindings.length} gas source bindings on this run —{' '}
          {data.gas_bindings.join(', ')}
        </div>
      )}
      <div>
        Will be out of date — {data.retained_results} retained results · {data.reports.length}{' '}
        reports
      </div>
      {data.reports.map((title, index) => (
        <div key={index}>{title}</div>
      ))}
    </div>
  );
}

const labels = {
  reread: 'Read again',
  move: 'Move file',
  remove: 'Take out of run',
  restore: 'Put back in run',
  replace: 'Replace the earlier version',
  keep_both: 'Keep both',
};

function Review({
  id,
  runId,
  filename,
  onChanged,
  change,
  choose,
  close,
}: Props & { change: SourceChange; choose: (next: SourceChange) => void; close: () => void }) {
  const { scopeKey } = useCurrentUser();
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const why = toRequiredChangeReasonPayload({ change_reason: reason, change_reason_note: note });
  const preview = useQuery({
    queryKey: ['source-change', scopeKey, id, change],
    queryFn: ({ signal }) => dataSourcesAPI.previewChange(id, change, signal),
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const command = useReceiptCommand<DataSourceReceipt>({
    onReceipt: ({ result }) => {
      let revision = result.data_revision;
      if (result.kind === 'run' && preview.data) {
        announce(scopeKey, result.id, result.data_revision);
        // Publication advances each locked run once. The move receipt names the destination.
        revision = String(BigInt(preview.data.impact.revision) + BigInt(1));
      }
      if (onChanged) onChanged(revision);
      else announce(scopeKey, runId, revision);
    },
    invalidate: [
      ['run-ingestions', scopeKey],
      ['curation-actions', scopeKey],
      ['notes', scopeKey],
      ['run-correction-history', scopeKey],
      ['run', scopeKey],
      ['run-data-sources', scopeKey],
      ['run-samples', scopeKey],
      ['run-assay-results', scopeKey],
      ['run-assay-count', scopeKey],
      ['data-library', scopeKey],
      ['runs', scopeKey],
      ['analysis', scopeKey],
      ['run-mapping-count', scopeKey],
    ],
    refusal: (error) =>
      isAPIError(error) && error.status < 500 ? { error: getApiErrorMessage(error) } : null,
  });
  async function confirm() {
    if (!preview.data || !why) return;
    const body = { ...change, ...why, review: preview.data.review };
    const receipt = await command.run(commandSignature('data_source.change', [id, body]), (key) =>
      dataSourcesAPI.change(id, body, key)
    );
    if (receipt) {
      if (receipt.result.kind === 'run') {
        toast.success(
          <Link to="/runs/$id" params={{ id: receipt.result.id }}>
            Open {preview.data.destination?.run_name ?? preview.data.displaced?.[0]?.run_name}
          </Link>
        );
      } else {
        toast.success('Run data updated');
      }
      close();
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next && !command.busy) close();
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-auto">
        <DialogHeader>
          <DialogTitle>{labels[change.action]}</DialogTitle>
          <DialogDescription className="sr-only">
            Review changes to this file and record why.
          </DialogDescription>
        </DialogHeader>
        <strong className="break-all">{filename}</strong>
        {preview.isPending && <div role="status">Checking affected data…</div>}
        {preview.error && <div role="alert">{getApiErrorMessage(preview.error)}</div>}
        {preview.data && (
          <>
            {preview.data.queued && (
              <div role="status" className="text-sm">
                {change.action === 'keep_both'
                  ? 'This file is large. Both versions will be kept.'
                  : 'This file is large. fermPlot takes the current version out of the run, then imports the new one. You can put the old version back.'}
                <div>
                  Corrections, quality marks, notes and clock alignment stay with the old version.
                  Manual mappings are copied for the same layout. New counts will be available after
                  import.
                </div>
                {(change.action === 'replace' || change.action === 'keep_both') && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={command.busy || command.uncertain}
                    onClick={() =>
                      choose({
                        ...change,
                        action: change.action === 'replace' ? 'keep_both' : 'replace',
                      })
                    }
                  >
                    {change.action === 'replace' ? 'Keep both instead' : 'Replace instead'}
                  </Button>
                )}
              </div>
            )}
            {preview.data.comparison && (
              <div className="space-y-2 text-sm">
                <strong>Same columns and units</strong>
                <div>
                  {preview.data.comparison.same} unchanged · {preview.data.comparison.added} new ·{' '}
                  {preview.data.comparison.changed_count} changed ·{' '}
                  {preview.data.comparison.missing} missing
                </div>
                {preview.data.comparison.changed.length > 0 && (
                  <details>
                    <summary>
                      Changed readings
                      {preview.data.comparison.changed_count >
                      preview.data.comparison.changed.length
                        ? ' (first 200)'
                        : ''}
                    </summary>
                    {preview.data.comparison.changed.map((cell) => (
                      <div key={JSON.stringify(cell)}>
                        {cell.column} at {cell.time} — {cell.old ?? 'missing'} →{' '}
                        {cell.new ?? 'missing'}
                      </div>
                    ))}
                  </details>
                )}
                {change.action === 'replace' && preview.data.comparison.left_behind.length > 0 && (
                  <div>
                    Stay with the earlier file — {preview.data.comparison.left_behind.join(', ')}
                  </div>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={command.busy || command.uncertain}
                  onClick={() =>
                    choose({
                      ...change,
                      action: change.action === 'replace' ? 'keep_both' : 'replace',
                    })
                  }
                >
                  {change.action === 'replace' ? 'Keep both instead' : 'Replace instead'}
                </Button>
              </div>
            )}
            {preview.data.destination && <strong>Leaving this run</strong>}
            {preview.data.replacement && <strong>Previous reading</strong>}
            {preview.data.displaced?.map((file, index) => (
              <div key={index}>
                <strong>Taking out {file.filename}</strong>
                <Impact data={file} />
              </div>
            ))}
            {change.action === 'restore' && <strong>Putting back {filename}</strong>}
            {change.action === 'replace' && preview.data.impact.alignments > 0 && (
              <div>
                Clock alignment stays with the earlier file. Check the replacement clock before
                using it.
              </div>
            )}
            <Impact data={preview.data.impact} />
            {preview.data.linked?.map((file, index) => (
              <div key={index}>
                <strong>
                  {change.action === 'restore'
                    ? 'Also putting back'
                    : 'Shared samples, also reading again'}{' '}
                  — {file.filename}
                </strong>
                <Impact data={file} />
                {!preview.data.queued && preview.data.revised?.[index] && (
                  <Impact data={preview.data.revised[index]} />
                )}
              </div>
            ))}
            {!preview.data.queued && preview.data.replacement && (
              <>
                <strong>New reading</strong>
                <Impact data={preview.data.replacement} />
                <div>
                  Corrections, notes and clock alignment stay with the previous reading. A different
                  layout also leaves manual mappings behind. Putting the earlier file back reverses
                  this change.
                </div>
              </>
            )}
            {preview.data.queued && preview.data.destination && (
              <strong>Import into {preview.data.destination.run_name}</strong>
            )}
            {!preview.data.queued && preview.data.destination && (
              <>
                <strong>Added to this run from the original file</strong>
                <Impact data={preview.data.destination} />
                <div>
                  Manual corrections, quality marks, notes and clock alignment stay with the
                  original source.
                </div>
              </>
            )}
            <ChangeReasonField
              reason={reason}
              note={note}
              onReasonChange={setReason}
              onNoteChange={setNote}
              required
              disabled={command.busy || command.uncertain}
            />
          </>
        )}
        {command.error && <div role="alert">{command.error}</div>}
        <DialogFooter>
          <Button variant="outline" disabled={command.busy} onClick={close}>
            Cancel
          </Button>
          <Button disabled={!why || !preview.data || command.busy} onClick={() => void confirm()}>
            {command.uncertain ? 'Retry' : labels[change.action]}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function VersionPicker({ choose }: { choose: (next: SourceChange) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: (error) =>
      isAPIError(error) && error.status < 500 ? { error: getApiErrorMessage(error) } : null,
  });
  async function check(file: File) {
    const receipt = await stage.run(
      commandSignature('source_files.stage', [file.name, file.size, file.lastModified]),
      (key) => sourceFilesAPI.stage(file, key)
    );
    if (receipt) choose({ action: 'replace', staged_file_id: receipt.result.id });
  }
  return (
    <>
      <input
        ref={input}
        hidden
        type="file"
        aria-label="New export"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (file) void check(file);
        }}
      />
      <Button
        size="sm"
        variant="outline"
        disabled={stage.busy}
        onClick={() => input.current?.click()}
      >
        Check newer file
      </Button>
      {stage.error && <div role="alert">{stage.error}</div>}
    </>
  );
}

export function SourceActions(props: Props) {
  const { principal } = useCurrentUser();
  const [reading, setReading] = useState(false);
  const [moving, setMoving] = useState(false);
  const [change, setChange] = useState<SourceChange | null>(null);
  if (!permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist')) return null;
  const action = props.removed ? 'restore' : 'remove';
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setChange({ action })}>
        {props.failed ? 'Put the old version back' : labels[action]}
      </Button>
      {!props.events && !props.removed && (
        <Button size="sm" variant="outline" onClick={() => setMoving(true)}>
          Move file
        </Button>
      )}
      {!props.events && !props.removed && (
        <Button size="sm" variant="outline" onClick={() => setReading(true)}>
          Read again
        </Button>
      )}
      {reading && (
        <SourceLayout
          choose={(next) => {
            setReading(false);
            setChange(next);
          }}
          close={() => setReading(false)}
        />
      )}
      {moving && (
        <SourceDestination
          choose={(next) => {
            setMoving(false);
            setChange(next);
          }}
          close={() => setMoving(false)}
        />
      )}
      {!props.removed && props.timeseries && <VersionPicker choose={setChange} />}
      {change && (
        <Review {...props} choose={setChange} change={change} close={() => setChange(null)} />
      )}
    </>
  );
}
