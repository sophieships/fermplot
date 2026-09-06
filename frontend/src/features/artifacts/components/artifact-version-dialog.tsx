'use client';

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
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { Input } from '@/components/ui/input';
import type {
  ArtifactKindName,
  ArtifactSpec,
  PreparationMode,
} from '@/lib/validation/artifacts.schema';
import { ArtifactFormBody } from './artifact-authoring';
import { buildArtifactSpec, emptyDraft, specToDraft } from '../lib/artifact-drafts';
import { useArtifactCommand } from '../hooks/use-artifact-command';
import { useReviewedRevision } from '../hooks/use-reviewed-revision';

/** A new definition of an existing artifact; the kind is fixed by the artifact that owns it. */
export function ArtifactVersionDialog({
  artifactId,
  kind,
  liveEtag,
  spec,
  disabled,
}: {
  artifactId: string;
  kind: ArtifactKindName;
  liveEtag: string | null;
  spec: ArtifactSpec | null;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(() => (spec ? specToDraft(spec) : emptyDraft(kind)));
  const [preparation, setPreparation] = useState<PreparationMode>('inline');
  const [errors, setErrors] = useState<string[]>([]);
  const command = useArtifactCommand(artifactId);
  const revision = useReviewedRevision(liveEtag);

  async function save() {
    if (revision.etag === null || revision.diverged) return;
    const built = buildArtifactSpec(draft);
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    const receipt = await command.addVersion(artifactId, built.spec, preparation, revision.etag);
    if (receipt) setOpen(false);
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) {
          setDraft(spec ? specToDraft(spec) : emptyDraft(kind));
          revision.review();
        }
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" disabled={disabled || liveEtag === null}>
          New version
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>New definition</DialogTitle>
          <DialogDescription>
            Every earlier payload, hash and pin stays exactly as it was.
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
          <label className="block text-sm">
            <span className="mb-1 block font-medium">Preparation</span>
            <select
              className={designSelectClass}
              value={preparation}
              onChange={(event) => setPreparation(event.target.value as PreparationMode)}
            >
              <option value="inline">Prepare now</option>
              <option value="async">Prepare in the background</option>
            </select>
          </label>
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
          {revision.diverged ? (
            <Alert variant="warning">
              <AlertDescription className="flex flex-wrap items-center gap-3">
                <span className="flex-1">
                  This artifact changed since this dialog opened. Your draft is preserved, and
                  nothing will be saved against the definition you started from. Read the
                  current definition behind this dialog, then continue.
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
              disabled={command.busy || revision.diverged || revision.etag === null}
            >
              {command.busy ? 'Saving…' : 'Save version'}
            </Button>
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
