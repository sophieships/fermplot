import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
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

const labels = { remove: 'Take out of run', restore: 'Put back in run' };

function Review({
  id,
  runId,
  filename,
  onChanged,
  change,
  close,
}: Props & { change: SourceChange; close: () => void }) {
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
      const revision = result.data_revision;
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
      toast.success(change.action === 'remove' ? 'File removed from run' : 'File restored');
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
            <Impact data={preview.data.impact} />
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

export function SourceActions(props: Props) {
  const { principal } = useCurrentUser();
  const [change, setChange] = useState<SourceChange | null>(null);
  if (!permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist')) return null;
  const action = props.removed ? 'restore' : 'remove';
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setChange({ action })}>
        {labels[action]}
      </Button>
      {change && <Review {...props} change={change} close={() => setChange(null)} />}
    </>
  );
}
