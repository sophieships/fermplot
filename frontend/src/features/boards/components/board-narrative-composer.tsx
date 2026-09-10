'use client';

import { useCallback, useState } from 'react';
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
import {
  type CitableEvidence,
  MarkdownFields,
} from '@/features/artifacts/components/artifact-form-fields';
import {
  buildArtifactSpec,
  draftBlockId,
  type MarkdownDraft,
} from '@/features/artifacts/lib/artifact-drafts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { ArtifactPayloadSchema } from '@/lib/validation/artifacts.schema';
import type { BoardCitationWrite } from '@/lib/validation/boards.schema';
import { refusalMessage } from '../lib/board-display';
import { type DraftItem, NARRATIVE_KIND, rebindCitations } from '../lib/board-document';

export interface ComposedNarrative {
  artifactId: string;
  title: string;
  materializationId: string;
  citations: BoardCitationWrite[];
}

function emptyDraft(): MarkdownDraft {
  return {
    kind: 'markdown:v1',
    title: '',
    blocks: [{ id: draftBlockId(), type: 'paragraph', text: '' }],
  };
}

function boardEvidence(items: readonly DraftItem[]): CitableEvidence[] {
  return items
    .filter((item) => item.kind !== NARRATIVE_KIND)
    .map((item) => ({ materializationId: item.shownMaterializationId, title: item.title }));
}

/**
 * Author a narrative against the evidence already on this board. Every citation names an
 * item's exact materialization, and the pins the board records are read back from the
 * saved narrative rather than assumed from the form.
 */
export function BoardNarrativeComposer({
  items,
  disabled,
  onComposed,
}: {
  items: readonly DraftItem[];
  disabled: boolean;
  onComposed: (narrative: ComposedNarrative) => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<MarkdownDraft>(emptyDraft);
  const [errors, setErrors] = useState<string[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const evidence = boardEvidence(items);

  const save = useCallback(async () => {
    const built = buildArtifactSpec(draft);
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    setFailure(null);
    setSaving(true);
    try {
      const receipt = await artifactsAPI.create(built.spec, 'inline', newIdempotencyKey());
      const saved = await artifactsAPI.get(receipt.result.id);
      const head = saved.data.head_materialization;
      const payload = ArtifactPayloadSchema.safeParse(head?.payload);
      if (!head || !payload.success || payload.data.kind !== 'markdown:v1') {
        setFailure(
          'The narrative was saved, but this build cannot read its citations, so it was not placed on the board.'
        );
        return;
      }
      const bound = rebindCitations(payload.data.citations, items, '');
      if (!bound.rebound) {
        setFailure(bound.reason);
        return;
      }
      setOpen(false);
      setDraft(emptyDraft());
      onComposed({
        artifactId: receipt.result.id,
        title: saved.data.artifact.title,
        materializationId: head.id,
        citations: bound.citations,
      });
    } catch (error) {
      setFailure(refusalMessage(error, 'The narrative could not be saved. Nothing was written.'));
    } finally {
      setSaving(false);
    }
  }, [draft, items, onComposed]);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" disabled={disabled}>
          Add narrative
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add narrative</DialogTitle>
          <DialogDescription>
            A citation pins the exact evidence its item shows now. Uncited text stays the author’s
            own and is never labelled a calculated fact.
          </DialogDescription>
        </DialogHeader>

        <label className="block text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">Title</span>
          <Input
            value={draft.title}
            onChange={(event) => setDraft({ ...draft, title: event.target.value })}
          />
        </label>

        {evidence.length === 0 ? (
          <Alert variant="warning">
            <AlertDescription>
              This board holds no evidence yet, so a narrative written here can cite nothing.
            </AlertDescription>
          </Alert>
        ) : null}

        <MarkdownFields
          draft={draft}
          evidence={evidence}
          onChange={(next) => setDraft(next as MarkdownDraft)}
        />

        {errors.length > 0 ? (
          <Alert variant="error">
            <AlertDescription>
              <p className="font-medium">This narrative is not complete:</p>
              <ul className="mt-1 list-disc pl-5">
                {errors.map((error) => (
                  <li key={error}>{error}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        ) : null}

        {failure ? (
          <Alert variant="error">
            <AlertDescription>{failure}</AlertDescription>
          </Alert>
        ) : null}

        <div className="flex flex-wrap gap-2">
          <Button onClick={() => void save()} disabled={saving}>
            {saving ? 'Saving…' : 'Save narrative and place it'}
          </Button>
          <Button variant="ghost" onClick={() => setOpen(false)}>
            Cancel
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
