import type { BoardDetail, BoardItemRead } from '@/lib/api/endpoints/boards';
import type { ArtifactKindName, ResolvedCitation } from '@/lib/validation/artifacts.schema';
import {
  BOARD_ITEM_LIMIT,
  type BoardCitationWrite,
  type BoardDocument,
  type BoardItemBinding,
} from '@/lib/validation/boards.schema';

import {
  DEFAULT_PUBLICATION_LAYOUT,
  type PublicationLayout,
} from '@/lib/validation/publication-layout.schema';

export const NARRATIVE_KIND = 'markdown:v1';

/** One item as the editor holds it: its submitted shape plus what the last read reported. */
export interface DraftItem {
  itemKey: string;
  artifactId: string;
  kind: ArtifactKindName;
  title: string;
  binding: BoardItemBinding;
  pinnedMaterializationId: string | null;
  caption: string;
  layout: PublicationLayout;
  detached: boolean;
  citations: BoardCitationWrite[];
  /** The evidence this item shows: the board read's for a placed item, the artifact head for a new one. */
  shownMaterializationId: string;
  /** What the last board read reported, or null for an item not yet saved. */
  shown: BoardItemRead | null;
}

export interface BoardDraft {
  title: string;
  items: DraftItem[];
}

export function draftItem(item: BoardItemRead): DraftItem {
  return {
    itemKey: item.item_key,
    artifactId: item.artifact_id,
    kind: item.kind,
    title: item.title,
    binding: item.binding,
    pinnedMaterializationId: item.binding === 'pinned' ? item.materialization_id : null,
    caption: item.caption ?? '',
    layout: item.layout,
    detached: false,
    citations: item.citations.map((citation) => ({
      evidence_item_key: citation.evidence_item_key,
      materialization_id: citation.materialization_id,
    })),
    shownMaterializationId: item.materialization_id,
    shown: item,
  };
}

export function placedItem(placed: {
  itemKey: string;
  artifactId: string;
  kind: ArtifactKindName;
  title: string;
  materializationId: string;
  citations: BoardCitationWrite[];
}): DraftItem {
  return {
    itemKey: placed.itemKey,
    artifactId: placed.artifactId,
    kind: placed.kind,
    title: placed.title,
    binding: 'current',
    pinnedMaterializationId: null,
    caption: '',
    layout: DEFAULT_PUBLICATION_LAYOUT,
    detached: false,
    citations: placed.citations,
    shownMaterializationId: placed.materializationId,
    shown: null,
  };
}

export function draftFromDetail(detail: BoardDetail): BoardDraft {
  return {
    title: detail.board.title,
    items: detail.items.map(draftItem),
  };
}

export function acknowledgeSave(
  draft: BoardDraft,
  submitted: BoardDraft,
  saved: BoardDraft
): BoardDraft {
  // Comparing serialized documents would discard spaces typed while the save was pending.
  if (draft === submitted) return saved;
  return {
    ...draft,
    items: draft.items.map((item) => {
      const before = submitted.items.find((entry) => entry.itemKey === item.itemKey);
      const after = saved.items.find((entry) => entry.itemKey === item.itemKey);
      if (!before || !after || after.artifactId !== item.artifactId) return item;
      if (item === before) return after;
      return {
        ...item,
        title: after.title,
        shown: after.shown,
        shownMaterializationId: item.pinnedMaterializationId ?? after.shownMaterializationId,
        detached: item.detached && !before.detached,
      };
    }),
  };
}

export function toDocument(draft: BoardDraft): BoardDocument {
  return {
    title: draft.title.trim(),
    items: draft.items.map((item) => ({
      item_key: item.itemKey,
      artifact_id: item.artifactId,
      binding: item.binding,
      pinned_materialization_id: item.pinnedMaterializationId,
      caption: item.caption.trim() === '' ? null : item.caption.trim(),
      layout: item.layout,
      detached: item.detached,
      citations: item.citations,
    })),
  };
}

export function nextItemKey(items: readonly DraftItem[]): string {
  const taken = new Set(items.map((item) => item.itemKey));
  for (let index = 1; index <= BOARD_ITEM_LIMIT + 1; index += 1) {
    const key = `item-${index}`;
    if (!taken.has(key)) return key;
  }
  return `item-${crypto.randomUUID().slice(0, 8)}`;
}

export function moved(items: readonly DraftItem[], index: number, delta: number): DraftItem[] {
  const target = index + delta;
  if (target < 0 || target >= items.length) return [...items];
  const next = [...items];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

/**
 * Drop one item and every citation that named it. A citation is never re-pointed at
 * another item: an unresolved pin is left for the author to review.
 */
export function withoutItem(items: readonly DraftItem[], itemKey: string): DraftItem[] {
  return items
    .filter((item) => item.itemKey !== itemKey)
    .map((item) =>
      item.citations.some((citation) => citation.evidence_item_key === itemKey)
        ? {
            ...item,
            citations: item.citations.filter((citation) => citation.evidence_item_key !== itemKey),
          }
        : item
    );
}

export type RebindResult =
  | { rebound: true; citations: BoardCitationWrite[] }
  | { rebound: false; reason: string };

/**
 * Bind a narrative's board pins to the citations its own saved evidence froze.
 *
 * The narrative's payload names artifacts and materializations; the board names item
 * keys. A cited artifact that is not on this board, or one shown by more than one item,
 * is reported rather than bound to a guess.
 */
export function rebindCitations(
  citations: readonly ResolvedCitation[],
  items: readonly DraftItem[],
  narrativeKey: string
): RebindResult {
  const bound: BoardCitationWrite[] = [];
  for (const citation of citations) {
    const candidates = items.filter(
      (item) => item.itemKey !== narrativeKey && item.artifactId === citation.artifact_id
    );
    if (candidates.length === 0) {
      return {
        rebound: false,
        reason: `This narrative cites artifact ${citation.artifact_id}, which no item on this board shows. Place that evidence before rebinding.`,
      };
    }
    if (candidates.length > 1) {
      return {
        rebound: false,
        reason: `Two items show artifact ${citation.artifact_id}, so the citation cannot be bound to one of them without a choice.`,
      };
    }
    bound.push({
      evidence_item_key: candidates[0].itemKey,
      materialization_id: citation.materialization_id,
    });
  }
  return { rebound: true, citations: bound };
}

/** True when the narrative's own saved evidence no longer froze the pins the board records. */
export function pinsDisagree(
  recorded: readonly BoardCitationWrite[],
  frozen: readonly ResolvedCitation[]
): boolean {
  const left = new Set(recorded.map((citation) => citation.materialization_id));
  const right = new Set(frozen.map((citation) => citation.materialization_id));
  return left.size !== right.size || [...left].some((id) => !right.has(id));
}

export function draftChanged(saved: BoardDraft, draft: BoardDraft): boolean {
  return JSON.stringify(toDocument(saved)) !== JSON.stringify(toDocument(draft));
}
