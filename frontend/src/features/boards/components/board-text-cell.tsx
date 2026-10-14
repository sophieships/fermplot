'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { designSelectClass, designTextareaClass } from '@/features/experiments/lib/design-utils';
import { NarrativeBlocks } from '@/features/artifacts/components/artifact-evidence';
import {
  buildArtifactSpec,
  citeEvidence,
  type CitedEvidence,
  markdownDraftBlocks,
  narrativeBlocks,
  narrativeTitle,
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

const UNTITLED = 'Text';

/**
 * A Markdown cell written in place on the board. On "Add to board" the source is read into
 * markdown:v1 blocks and saved as a narrative artifact; the pins the board records are read
 * back from the saved narrative rather than assumed from the cell.
 */
export function BoardTextCell({
  items,
  onComposed,
  onDiscard,
}: {
  items: readonly DraftItem[];
  onComposed: (narrative: ComposedNarrative) => void;
  onDiscard: () => void;
}) {
  const [source, setSource] = useState('');
  const [citations, setCitations] = useState<CitedEvidence[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const editor = useRef<HTMLTextAreaElement | null>(null);
  const caret = useRef<number | null>(null);

  const evidence = items
    .map((item, index) => ({ item, position: index + 1 }))
    .filter(({ item }) => item.kind !== NARRATIVE_KIND);

  const blocks = useMemo(
    () => narrativeBlocks(markdownDraftBlocks(source), citations),
    [citations, source]
  );
  const numbers = useMemo(
    () => new Map(citations.map((citation, index) => [citation.materializationId, index + 1])),
    [citations]
  );

  useEffect(() => {
    editor.current?.focus();
  }, []);

  useEffect(() => {
    const at = caret.current;
    if (at === null || !editor.current) return;
    caret.current = null;
    editor.current.focus();
    editor.current.setSelectionRange(at, at);
  }, [source]);

  const insertCitation = (itemKey: string) => {
    const chosen = items.find((item) => item.itemKey === itemKey);
    if (!chosen) return;
    const cited = citeEvidence(
      citations,
      { materializationId: chosen.shownMaterializationId, title: chosen.title },
      ''
    );
    const start = editor.current?.selectionStart ?? source.length;
    const end = editor.current?.selectionEnd ?? source.length;
    caret.current = start + cited.markup.length;
    setCitations(cited.citations);
    setSource(`${source.slice(0, start)}${cited.markup}${source.slice(end)}`);
  };

  const save = useCallback(async () => {
    if (blocks.length === 0) {
      setErrors(['Write some text before adding it to the board.']);
      return;
    }
    const built = buildArtifactSpec({
      kind: 'markdown:v1',
      title: narrativeTitle(blocks) || UNTITLED,
      blocks: markdownDraftBlocks(source),
      citations,
    });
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
          'The text was saved, but this build cannot read its citations, so it was not placed on the board.'
        );
        return;
      }
      const bound = rebindCitations(payload.data.citations, items, '');
      if (!bound.rebound) {
        setFailure(bound.reason);
        return;
      }
      onComposed({
        artifactId: receipt.result.id,
        title: saved.data.artifact.title,
        materializationId: head.id,
        citations: bound.citations,
      });
    } catch (error) {
      setFailure(refusalMessage(error, 'The text could not be saved. Nothing was written.'));
    } finally {
      setSaving(false);
    }
  }, [blocks, citations, items, onComposed, source]);

  return (
    <section aria-label="New text" className="space-y-3">
      <textarea
        ref={editor}
        aria-label="Text"
        className={`${designTextareaClass} min-h-40 font-mono text-sm`}
        placeholder="Markdown: # heading, - list, **bold**, *italic*"
        value={source}
        onChange={(event) => setSource(event.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Insert citation"
          className={`${designSelectClass} w-auto`}
          value=""
          disabled={evidence.length === 0}
          title={evidence.length === 0 ? 'This board holds no evidence to cite yet' : undefined}
          onChange={(event) => insertCitation(event.target.value)}
        >
          <option value="">Insert citation…</option>
          {evidence.map(({ item, position }) => (
            <option key={item.itemKey} value={item.itemKey}>
              {position} · {item.title}
            </option>
          ))}
        </select>
        <Button onClick={() => void save()} disabled={saving}>
          {saving ? 'Saving…' : 'Add to board'}
        </Button>
        <Button variant="ghost" disabled={saving} onClick={onDiscard}>
          Discard
        </Button>
      </div>

      {blocks.length > 0 ? (
        <section aria-label="Preview" className="space-y-3 border-l-2 pl-4 text-sm leading-relaxed">
          <NarrativeBlocks blocks={blocks} numbers={numbers} />
          {numbers.size > 0 ? (
            <ol className="text-muted-foreground text-xs">
              {citations.map((citation, index) => (
                <li key={citation.materializationId}>
                  [{index + 1}] {citation.title}
                </li>
              ))}
            </ol>
          ) : null}
        </section>
      ) : null}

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

      {failure ? (
        <Alert variant="error">
          <AlertDescription>{failure}</AlertDescription>
        </Alert>
      ) : null}
    </section>
  );
}
