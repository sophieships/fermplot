import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import { useUnitSymbols } from '@/hooks/use-unit-symbols';
import type { SourceProfileRevision as Revision } from '@/lib/api/endpoints/source-profiles';
import { countLabel } from '@/lib/count-label';
import { humanizeCode } from '@/lib/status';
import { useExampleFile } from '../hooks/use-example-file';
import { useProfileDecision } from '../hooks/use-profile-approval';
import { boundRefusal, CommandError, ReasonedButton } from './layout-review-approve';
import { RevisionEvidence, useRevisionPreview } from './revision-evidence';
import { SourceReviewProgress } from './source-review-progress';

function display(value: unknown): string {
  if (value == null) return '—';
  if (Array.isArray(value)) return value.map(display).join(' · ');
  if (typeof value === 'object')
    return Object.entries(value)
      .filter(([, v]) => v != null)
      .map(([k, v]) => {
        if (typeof v === 'number' && k === 'time_column') return `Time in table column ${v + 1}`;
        if (typeof v === 'number' && k === 'column') return `Table column ${v + 1}`;
        return `${humanizeCode(k)} ${display(v)}`;
      })
      .join(' · ');
  return String(value);
}

function ProposedSettings({ revision, previous }: { revision: Revision; previous?: Revision }) {
  const metrics = useSelectedMetrics(
    [previous, revision].flatMap((item) =>
      Object.values(item?.channels ?? {}).flatMap((rule) =>
        rule.action === 'metric' ? [rule.metric_id] : []
      )
    )
  );
  const units = useUnitSymbols();
  function settings(item?: Revision) {
    const rows = new Map<string, string>();
    if (!item) return rows;
    for (const [key, value] of Object.entries(item.layout)) {
      if (key === 'columns' && Array.isArray(value)) {
        value.forEach((role, index) => rows.set(`Table column ${index + 1}`, display(role)));
      } else if (key !== 'grammar_version' && value != null)
        rows.set(humanizeCode(key), display(value));
    }
    if (item.sample_order) rows.set('Sample order', humanizeCode(item.sample_order));
    if (item.example_timezone) rows.set('Time zone', item.example_timezone);
    for (const [channel, rule] of Object.entries(item.channels)) {
      const name =
        rule.action === 'ignore'
          ? `Ignore · ${humanizeCode(rule.reason)}`
          : [
              metrics.data.find((metric) => metric.id === rule.metric_id)?.display_name ??
                rule.metric_id,
              rule.unit_id ? (units.get(rule.unit_id) ?? rule.unit_id) : 'File unit',
            ].join(' · ');
      rows.set(`Channel · ${channel}`, name);
    }
    return rows;
  }
  const before = settings(previous);
  const after = settings(revision);
  const keys = Array.from(new Set([...after.keys(), ...before.keys()]));
  const changed = keys.filter((key) => before.get(key) !== after.get(key));
  const [showAll, setShowAll] = useState(false);
  return (
    <details open={Boolean(previous)}>
      <summary className="cursor-pointer text-sm font-medium">
        {previous
          ? `${countLabel(changed.length, 'change')} from revision ${previous.revision_number}`
          : 'Proposed settings'}
      </summary>
      {previous && changed.length < keys.length && (
        <Button variant="link" onClick={() => setShowAll(!showAll)}>
          {showAll ? 'Show changes only' : 'Show all settings'}
        </Button>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Setting</TableHead>
            {previous && <TableHead>Approved</TableHead>}
            <TableHead>Proposed</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {(previous && !showAll ? changed : keys).map((key) => (
            <TableRow key={key}>
              <TableCell>{key}</TableCell>
              {previous && (
                <TableCell className="whitespace-normal">{before.get(key) ?? '—'}</TableCell>
              )}
              <TableCell className="whitespace-normal">{after.get(key) ?? '—'}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </details>
  );
}

export default function RevisionReview({
  revision,
  previous,
  superseded,
}: {
  revision: Revision;
  previous?: Revision;
  superseded: boolean;
}) {
  const example = useExampleFile(revision.example_source_file_id);
  const second = useExampleFile();
  const original = useRevisionPreview(example.stagedId, revision);
  const validation = useRevisionPreview(second.stagedId, revision);
  const command = useProfileDecision();
  const [retry, setRetry] = useState<() => void>();
  const { preview } = original;
  function approvalReason() {
    if (superseded)
      return 'A newer revision is approved. Reject this proposal or check profile history.';
    if (revision.stale_rules.length)
      return 'The catalog changed. Reject this proposal and request updated rules.';
    if (!example.stagedId) return 'Restage the original example to preview it.';
    if (original.mismatch || (preview && preview.sha256 !== revision.example_sha256))
      return 'Choose the original example.';
    if (boundRefusal(original.failed?.error))
      return 'Reject this proposal and request a smaller example for the next revision.';
    if (original.failed)
      return 'Retry the preview or reject this proposal and request a readable example.';
    if (original.busy || !preview) return 'Reading the example…';
    if (preview.refusal || original.vessels?.refusal)
      return 'Reject the refused layout and request a corrected proposal.';
    if (command.conflict) return 'Preview the example again before approving.';
    return null;
  }
  const reason = approvalReason();
  const checking = second.stagedId && validation.busy && !validation.failed;
  const working =
    command.busy || command.uncertain || example.busy || second.busy || Boolean(checking);
  function decide(approve: boolean) {
    if (approve && (reason || !preview)) return;
    const approval =
      approve && preview
        ? { source_file_id: preview.id, preview_digest: preview.preview_digest }
        : null;
    const submit = () =>
      void command.decide({ profileId: revision.profile_id, revisionId: revision.id }, approval);
    setRetry(() => submit);
    submit();
  }
  if (command.receipt) {
    return (
      <Alert variant="success">
        <AlertDescription>
          Revision {revision.revision_number}{' '}
          {command.receipt.operation === 'source_profiles.reject_revision'
            ? 'rejected'
            : 'approved'}
          .
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <section aria-label="Pending revision" className="min-w-0 space-y-4 border-y py-5">
      <div>
        <h2 className="text-lg font-semibold">Review revision {revision.revision_number}</h2>
        <div className="text-sm">Proposed by {revision.proposed_by}</div>
        <div className="text-muted-foreground font-mono text-xs break-all">
          Example SHA-256 · {revision.example_sha256}
        </div>
      </div>
      <ProposedSettings revision={revision} previous={previous} />
      {example.stagedId && <SourceReviewProgress id={example.stagedId} />}
      {example.stagedId && <RevisionEvidence revision={revision} evidence={original} />}
      <div className="flex flex-wrap items-end gap-3">
        {example.input('Restage example', working)}
        {example.stagedId && (
          <Button
            variant="outline"
            disabled={working || (original.busy && !original.failed)}
            onClick={() => {
              command.reset();
              void original.refresh();
            }}
          >
            Preview again
          </Button>
        )}
      </div>
      {reason === null && (
        <section className="space-y-3 border-t pt-4" aria-label="Second export">
          {second.input('Check a second export before batch use', working)}
          {second.stagedId && <SourceReviewProgress id={second.stagedId} />}
          {second.stagedId && (
            <RevisionEvidence evidence={validation} original={original} revision={revision} />
          )}
        </section>
      )}
      <CommandError error={command.error} />
      <div className="flex flex-wrap items-start gap-3">
        {command.uncertain ? (
          <Button onClick={retry} disabled={command.busy}>
            Retry decision
          </Button>
        ) : (
          <>
            <ReasonedButton
              label={`Approve revision ${revision.revision_number}`}
              busy={working}
              reason={reason}
              onClick={() => decide(true)}
            />
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button size="lg" variant="outline" disabled={working}>
                  Reject revision
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Reject revision {revision.revision_number}?</AlertDialogTitle>
                  <AlertDialogDescription>
                    A rejected revision cannot be approved later.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction disabled={working} onClick={() => decide(false)}>
                    Reject revision
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          </>
        )}
      </div>
    </section>
  );
}
