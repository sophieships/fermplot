'use client';

import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { CitationState } from '@/lib/api/endpoints/boards';
import { ArtifactPayloadSchema, type ResolvedCitation } from '@/lib/validation/artifacts.schema';
import type { BoardCitationWrite } from '@/lib/validation/boards.schema';
import { citationStateMeta } from '../lib/board-display';
import { type DraftItem, pinsDisagree, rebindCitations } from '../lib/board-document';

function frozenCitations(materialization: ArtifactMaterializationRead | undefined): {
  citations: ResolvedCitation[];
  readable: boolean;
} {
  if (!materialization) return { citations: [], readable: false };
  const parsed = ArtifactPayloadSchema.safeParse(materialization.payload);
  if (!parsed.success || parsed.data.kind !== 'markdown:v1') {
    return { citations: [], readable: false };
  }
  return { citations: parsed.data.citations, readable: true };
}

/**
 * The evidence pins one narrative item holds, the state the board read reported for
 * each, and the two-step rebind. A pin is never moved by a refresh, a reorder or a
 * removal: only an explicit rebind against the narrative's own saved evidence moves it.
 */
export function BoardItemCitations({
  item,
  items,
  materialization,
  states,
  disabled,
  editable,
  onRebind,
}: {
  item: DraftItem;
  items: readonly DraftItem[];
  materialization: ArtifactMaterializationRead | undefined;
  states: Record<string, CitationState>;
  disabled: boolean;
  editable: boolean;
  onRebind: (citations: BoardCitationWrite[]) => void;
}) {
  const [refusal, setRefusal] = useState<string | null>(null);
  const { citations: frozen, readable } = frozenCitations(materialization);
  const stale = readable && pinsDisagree(item.citations, frozen);
  const older = item.citations.filter((citation) => states[citation.evidence_item_key] === 'older');

  const rebind = () => {
    const result = rebindCitations(frozen, items, item.itemKey);
    if (!result.rebound) {
      setRefusal(result.reason);
      return;
    }
    setRefusal(null);
    onRebind(result.citations);
  };

  return (
    <section aria-label={`Citations of ${item.title}`} className="space-y-2">
      <h4 className="text-muted-foreground text-xs">Citation pins</h4>
      {item.citations.length === 0 ? (
        <p className="text-sm">This narrative cites no evidence on this board.</p>
      ) : (
        <ul className="space-y-2 text-xs">
          {item.citations.map((citation) => {
            const state = states[citation.evidence_item_key] ?? 'current';
            const cited = items.find((entry) => entry.itemKey === citation.evidence_item_key);
            return (
              <li key={citation.evidence_item_key} className="flex flex-wrap items-center gap-2">
                <StatusMetaBadge meta={citationStateMeta(state)} />
                <span className="font-medium">{cited?.title ?? citation.evidence_item_key}</span>
                <span className="text-muted-foreground break-all">
                  materialization {citation.materialization_id}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {older.length > 0 ? (
        <Alert variant="warning">
          <AlertDescription>
            {older.length === 1 ? 'One citation names' : `${older.length} citations name`} evidence
            that is no longer what its item shows. The pin stays where its author put it. Rebinding
            is two explicit steps: publish a new version of{' '}
            <Link className="underline" to="/artifacts/$id" params={{ id: item.artifactId }}>
              this narrative
            </Link>{' '}
            citing the current evidence, then rebind the pins here and save.
          </AlertDescription>
        </Alert>
      ) : null}

      {stale && editable ? (
        <Alert variant="warning">
          <AlertDescription className="flex flex-wrap items-center gap-3">
            <span className="flex-1">
              This narrative’s saved evidence now freezes a different set of citations than the
              board records. Rebind the pins to that set, then save the board.
            </span>
            <Button variant="outline" size="sm" disabled={disabled} onClick={rebind}>
              Rebind citations
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {!readable && materialization ? (
        <Badge variant="outline">Citations unreadable under this build</Badge>
      ) : null}

      {refusal ? (
        <Alert variant="error">
          <AlertDescription>{refusal}</AlertDescription>
        </Alert>
      ) : null}
    </section>
  );
}
