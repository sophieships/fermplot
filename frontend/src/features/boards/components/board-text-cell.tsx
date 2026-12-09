import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { OptionSelect } from '@/components/option-select';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { NarrativeBlocks } from '@/features/artifacts/components/artifact-evidence';
import { useArtifactCommand } from '@/features/artifacts/hooks/use-artifact-command';
import { savedArtifact } from '@/features/artifacts/hooks/use-artifact-save';
import {
  buildArtifactSpec,
  type CitedEvidence,
  citedInOrder,
  citeEvidence,
  markdownDraftBlocks,
  narrativeBlocks,
  narrativeTitle,
} from '@/features/artifacts/lib/artifact-drafts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { textareaClass } from '@/lib/textarea-class';
import { cn } from '@/lib/utils';
import { ArtifactPayloadSchema } from '@/lib/validation/artifacts.schema';
import { BOARD_ITEM_LIMIT, type BoardCitationWrite } from '@/lib/validation/boards.schema';
import { refusalMessage } from '../lib/board-display';
import { type DraftItem, NARRATIVE_KIND, rebindCitations } from '../lib/board-document';

export interface ComposedNarrative {
  artifactId: string;
  title: string;
  materializationId: string;
  citations: BoardCitationWrite[];
}

const UNTITLED = 'Text';
const FULL = `The board holds ${BOARD_ITEM_LIMIT} items, the most it can take. Remove one before adding text.`;

export function BoardTextCell({
  items,
  held,
  onComposed,
  onDiscard,
  onSaving,
}: {
  items: readonly DraftItem[];
  held: boolean;
  onComposed: (narrative: ComposedNarrative) => void;
  onDiscard: () => void;
  onSaving: (saving: boolean) => void;
}) {
  const [source, setSource] = useState('');
  const [citations, setCitations] = useState<CitedEvidence[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [linkUnavailable, setLinkUnavailable] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const editor = useRef<HTMLTextAreaElement | null>(null);
  const citationCaret = useRef<number | null>(null);
  const latestItems = useRef(items);
  const command = useArtifactCommand(null);
  const created = useRef<{ source: string; citations: CitedEvidence[]; artifactId: string } | null>(
    null
  );
  const written = useRef<
    | (Omit<ComposedNarrative, 'citations'> & {
        source: string;
        citations: CitedEvidence[];
        frozen: Parameters<typeof rebindCitations>[0];
      })
    | null
  >(null);

  useEffect(() => {
    latestItems.current = items;
  }, [items]);

  const evidence = items
    .map((item, index) => ({ item, position: index + 1 }))
    .filter(({ item }) => item.kind !== NARRATIVE_KIND);

  const blocks = useMemo(
    () => narrativeBlocks(markdownDraftBlocks(source), citations),
    [citations, source]
  );
  const cited = useMemo(() => citedInOrder(blocks), [blocks]);
  const numbers = useMemo(
    () => new Map(cited.map(({ materializationId }, index) => [materializationId, index + 1])),
    [cited]
  );
  const titles = new Map(citations.map((citation) => [citation.materializationId, citation.title]));

  useEffect(() => {
    editor.current?.focus();
  }, []);

  function focusAfterCitation(event: Event) {
    const caret = citationCaret.current;
    citationCaret.current = null;
    if (caret === null || !editor.current) return;
    event.preventDefault();
    editor.current.focus();
    editor.current.setSelectionRange(caret, caret);
  }

  const insertCitation = (itemKey: string) => {
    const chosen = items.find((item) => item.itemKey === itemKey);
    if (!chosen) return;
    const next = citeEvidence(
      citations,
      { materializationId: chosen.shownMaterializationId, title: chosen.title },
      ''
    );
    const start = editor.current?.selectionStart ?? source.length;
    const end = editor.current?.selectionEnd ?? source.length;
    citationCaret.current = start + next.markup.length;
    setCitations(next.citations);
    setSource(`${source.slice(0, start)}${next.markup}${source.slice(end)}`);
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
    if (latestItems.current.length >= BOARD_ITEM_LIMIT) {
      setErrors([FULL]);
      return;
    }
    setErrors([]);
    setFailure(null);
    setSaving(true);
    onSaving(true);
    try {
      let artifact =
        written.current?.source === source && written.current.citations === citations
          ? written.current
          : null;
      if (!artifact) {
        let artifactId =
          created.current?.source === source && created.current.citations === citations
            ? created.current.artifactId
            : null;
        if (artifactId === null) {
          const receipt = await command.create(built.spec, 'inline');
          if (!receipt) return;
          const saved = await savedArtifact(receipt.result);
          if (!saved) {
            setLinkUnavailable(true);
            setFailure('The text was saved, but its artifact could not be opened.');
            return;
          }
          artifactId = saved.artifactId;
          created.current = { source, citations, artifactId };
        }
        const saved = await artifactsAPI.get(artifactId);
        const head = saved.data.head_materialization;
        const payload = ArtifactPayloadSchema.safeParse(head?.payload);
        if (!head || !payload.success || payload.data.kind !== 'markdown:v1') {
          setFailure(
            'The text was saved, but this build cannot read its citations, so it was not placed on the board.'
          );
          return;
        }
        artifact = {
          source,
          citations,
          artifactId,
          title: saved.data.artifact.title,
          materializationId: head.id,
          frozen: payload.data.citations,
        };
        written.current = artifact;
      }
      if (latestItems.current.length >= BOARD_ITEM_LIMIT) {
        setFailure(`The text was saved as an artifact, but it was not placed. ${FULL}`);
        return;
      }
      const bound = rebindCitations(artifact.frozen, latestItems.current, '');
      if (!bound.rebound) {
        setFailure(bound.reason);
        return;
      }
      onComposed({
        artifactId: artifact.artifactId,
        title: artifact.title,
        materializationId: artifact.materializationId,
        citations: bound.citations,
      });
    } catch (error) {
      setFailure(
        refusalMessage(
          error,
          'The text was saved but could not be read back. Add it to the board again; it will not be saved twice.'
        )
      );
    } finally {
      setSaving(false);
      onSaving(false);
    }
  }, [blocks, citations, command, onComposed, onSaving, source]);

  return (
    <section aria-label="New text" className="space-y-3">
      <textarea
        ref={editor}
        aria-label="Text"
        className={cn(textareaClass, 'min-h-40 font-mono')}
        placeholder="Markdown: # heading, - list, **bold**, *italic*"
        value={source}
        readOnly={saving}
        onChange={(event) => setSource(event.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <OptionSelect
          aria-label="Insert citation"
          className="w-56"
          value=""
          onCloseAutoFocus={focusAfterCitation}
          placeholder="Insert citation…"
          disabled={saving || evidence.length === 0}
          title={evidence.length === 0 ? 'This board holds no evidence to cite yet' : undefined}
          onChange={insertCitation}
          options={evidence.map(({ item, position }) => ({
            value: item.itemKey,
            label: `${position} · ${item.title}`,
          }))}
        />
        <Button onClick={() => void save()} disabled={saving || held || linkUnavailable}>
          {saving ? 'Saving…' : 'Add to board'}
        </Button>
        <Button variant="ghost" disabled={saving} onClick={onDiscard}>
          Discard
        </Button>
      </div>

      {blocks.length > 0 ? (
        <section aria-label="Preview" className="space-y-3 border-l-2 pl-4 text-sm leading-relaxed">
          <NarrativeBlocks blocks={blocks} numbers={numbers} />
          {cited.length > 0 ? (
            <ol className="text-muted-foreground text-xs">
              {cited.map(({ materializationId, label }, index) => (
                <li key={materializationId}>
                  [{label ?? index + 1}] {titles.get(materializationId)}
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

      {(failure ?? command.error) ? (
        <Alert variant="error">
          <AlertDescription>{failure ?? command.error}</AlertDescription>
        </Alert>
      ) : null}
    </section>
  );
}
