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
import { designSelectClass, designTextareaClass } from '@/features/experiments/lib/design-utils';
import {
  buildArtifactSpec,
  type MarkdownDraft,
  type NarrativeDraftBlock,
} from '@/features/artifacts/lib/artifact-drafts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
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

const EMPTY: MarkdownDraft = {
  kind: 'markdown:v1',
  title: '',
  blocks: [{ type: 'paragraph', text: '', citationId: '', citationLabel: '' }],
};

function evidenceOptions(items: readonly DraftItem[]) {
  return items
    .filter((item) => item.kind !== NARRATIVE_KIND)
    .map((item) => ({
      itemKey: item.itemKey,
      title: item.title,
      materializationId: item.shownMaterializationId,
    }));
}

function BlockEditor({
  block,
  options,
  onChange,
}: {
  block: NarrativeDraftBlock;
  options: ReturnType<typeof evidenceOptions>;
  onChange: (block: NarrativeDraftBlock) => void;
}) {
  if (block.type === 'heading') {
    return (
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Heading</span>
        <Input value={block.text} onChange={(event) => onChange({ ...block, text: event.target.value })} />
      </label>
    );
  }
  if (block.type === 'list') {
    return (
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Items, one per line</span>
        <textarea
          className={designTextareaClass}
          rows={3}
          value={block.items}
          onChange={(event) => onChange({ ...block, items: event.target.value })}
        />
      </label>
    );
  }
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="block text-sm sm:col-span-2">
        <span className="text-muted-foreground mb-1 block text-xs">Paragraph</span>
        <textarea
          className={designTextareaClass}
          rows={3}
          value={block.text}
          onChange={(event) => onChange({ ...block, text: event.target.value })}
        />
      </label>
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Cited evidence on this board</span>
        <select
          className={designSelectClass}
          value={block.citationId}
          onChange={(event) => onChange({ ...block, citationId: event.target.value })}
        >
          <option value="">No citation — the author’s own text</option>
          {options.map((option) => (
            <option key={option.itemKey} value={option.materializationId}>
              {option.title}
            </option>
          ))}
        </select>
      </label>
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Citation label</span>
        <Input
          value={block.citationLabel}
          onChange={(event) => onChange({ ...block, citationLabel: event.target.value })}
        />
      </label>
    </div>
  );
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
  const [draft, setDraft] = useState<MarkdownDraft>(EMPTY);
  const [errors, setErrors] = useState<string[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const options = evidenceOptions(items);

  const setBlocks = (blocks: NarrativeDraftBlock[]) => setDraft({ ...draft, blocks });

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
      const receipt = await artifactsAPI.create(built.spec, 'inline', `ui-${crypto.randomUUID()}`);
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
      setDraft(EMPTY);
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
          <Input value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
        </label>

        {options.length === 0 ? (
          <Alert variant="warning">
            <AlertDescription>
              This board holds no evidence yet, so a narrative written here can cite nothing.
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="space-y-4">
          {draft.blocks.map((block, index) => (
            <fieldset key={`block:${index}`} className="rounded-md border p-3">
              <legend className="px-1 text-xs font-medium">
                {block.type} {index + 1}
              </legend>
              <BlockEditor
                block={block}
                options={options}
                onChange={(next) =>
                  setBlocks(draft.blocks.map((entry, position) => (position === index ? next : entry)))
                }
              />
              <div className="mt-3 flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={index === 0}
                  onClick={() => {
                    const next = [...draft.blocks];
                    [next[index - 1], next[index]] = [next[index], next[index - 1]];
                    setBlocks(next);
                  }}
                >
                  Move up
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={index === draft.blocks.length - 1}
                  onClick={() => {
                    const next = [...draft.blocks];
                    [next[index], next[index + 1]] = [next[index + 1], next[index]];
                    setBlocks(next);
                  }}
                >
                  Move down
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={draft.blocks.length === 1}
                  onClick={() => setBlocks(draft.blocks.filter((_, position) => position !== index))}
                >
                  Remove block
                </Button>
              </div>
            </fieldset>
          ))}
        </div>

        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setBlocks([...draft.blocks, { type: 'heading', level: 2, text: '' }])}
          >
            Add heading
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              setBlocks([...draft.blocks, { type: 'paragraph', text: '', citationId: '', citationLabel: '' }])
            }
          >
            Add paragraph
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setBlocks([...draft.blocks, { type: 'list', ordered: false, items: '' }])}
          >
            Add list
          </Button>
        </div>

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
