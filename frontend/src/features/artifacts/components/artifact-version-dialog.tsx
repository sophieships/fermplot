import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import type { ArtifactKindName, ArtifactSpec } from '@/lib/validation/artifacts.schema';
import { type ArtifactCommandReceipt, useArtifactCommand } from '../hooks/use-artifact-command';
import { useReviewedRevision } from '../hooks/use-reviewed-revision';
import {
  type ArtifactDraft,
  buildArtifactSpec,
  emptyDraft,
  specToDraft,
} from '../lib/artifact-drafts';
import { ArtifactFormBody } from './artifact-authoring';

type Submission = { draft: ArtifactDraft; spec: ArtifactSpec; etag: string };

/** A new definition of an existing artifact; the kind is fixed by the artifact that owns it. */
export function ArtifactVersionDialog({
  artifactId,
  kind,
  liveEtag,
  spec,
  disabled,
  disabledReasonId,
  onReceipt,
}: {
  artifactId: string;
  kind: ArtifactKindName;
  liveEtag: string | null;
  spec: ArtifactSpec | null;
  disabled: boolean;
  disabledReasonId?: string;
  onReceipt?: (receipt: ArtifactCommandReceipt) => void;
}) {
  const [{ open, draft }, setEditor] = useState(() => ({
    open: false,
    draft: spec ? specToDraft(spec) : emptyDraft(kind),
  }));
  const [submitted, setSubmitted] = useState<Submission | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const command = useArtifactCommand(artifactId, onReceipt);
  const result = command.receipt?.result;
  const revision = useReviewedRevision(
    liveEtag,
    result?.kind === 'artifact' && liveEtag === `"artifact:${result.id}:${result.record_revision}"`
  );
  const retry = command.uncertain ? submitted : null;

  function changeOpen(next: boolean) {
    if (next && !command.busy && !retry) {
      setErrors([]);
      setEditor({ open: true, draft: spec ? specToDraft(spec) : emptyDraft(kind) });
      revision.review();
    } else {
      setEditor((current) => ({ ...current, open: next }));
    }
  }

  function setDraft(next: ArtifactDraft) {
    setErrors([]);
    setEditor((current) => ({ ...current, draft: next }));
  }

  async function send(attempt: Submission) {
    const receipt = await command.addVersion(artifactId, attempt.spec, attempt.etag);
    if (receipt) {
      setSubmitted(null);
      setEditor((current) =>
        current.draft === attempt.draft ? { ...current, open: false } : current
      );
    }
  }

  function save() {
    if (disabled || command.busy) return;
    if (retry) return send(retry);
    if (revision.etag === null || revision.diverged) return;
    const built = buildArtifactSpec(draft);
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    if (
      spec?.kind === 'timeseries:v1' &&
      spec.query.metric_ids?.length === 0 &&
      built.spec.kind === 'timeseries:v1' &&
      built.spec.query.metric_ids === null
    ) {
      setErrors(['Choose at least one metric for this chart.']);
      return;
    }
    setErrors([]);
    const attempt = { draft, spec: built.spec, etag: revision.etag };
    setSubmitted(attempt);
    return send(attempt);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button
          variant="outline"
          aria-describedby={disabledReasonId}
          disabled={disabled || liveEtag === null}
        >
          New version
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>New definition</DialogTitle>
          <DialogDescription className="sr-only">
            Form to add a new version of this artifact.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <label className="block text-sm">
            <span className="mb-1 block font-medium">Title</span>
            <Input
              value={draft.title}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            />
          </label>
          <ArtifactFormBody draft={draft} onChange={setDraft} />
          {errors.length > 0 ? (
            <Alert variant="error">
              <AlertDescription>
                <ul className="list-disc pl-5">
                  {errors.map((error) => (
                    <li key={error}>{error}</li>
                  ))}
                </ul>
              </AlertDescription>
            </Alert>
          ) : null}
          {command.error ? (
            <Alert variant="error">
              <AlertDescription>{command.error}</AlertDescription>
            </Alert>
          ) : null}
          {revision.diverged && !retry && !command.busy ? (
            <Alert variant="warning">
              <AlertDescription layout="row">
                <span className="flex-1">
                  This artifact changed since this dialog opened. Your draft is preserved, and
                  nothing will be saved against the definition you started from. Read the current
                  definition behind this dialog, then continue.
                </span>
                <Button variant="outline" size="sm" onClick={revision.review}>
                  Review and continue
                </Button>
              </AlertDescription>
            </Alert>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => void save()}
              disabled={
                disabled ||
                command.busy ||
                (!retry && (revision.diverged || revision.etag === null))
              }
            >
              {command.busy ? 'Saving…' : retry ? 'Retry original save' : 'Save version'}
            </Button>
            <Button type="button" variant="ghost" onClick={() => changeOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
