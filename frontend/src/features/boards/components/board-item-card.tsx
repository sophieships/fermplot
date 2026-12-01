'use client';

import { Link } from '@tanstack/react-router';
import { OptionSelect } from '@/components/option-select';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { freshnessBadges, KIND_LABELS } from '@/features/artifacts/lib/artifact-display';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { CitationState } from '@/lib/api/endpoints/boards';
import {
  DEFAULT_RENDER_TIME_ZONE,
  EVIDENCE_CHART_HEIGHT_PX,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { textareaClass } from '@/lib/textarea-class';
import { cn } from '@/lib/utils';
import { RENDERER_PROFILE } from '@/lib/validation/artifacts.schema';
import type {
  BoardCitationWrite,
  BoardItemBinding,
  BoardMode,
} from '@/lib/validation/boards.schema';
import {
  authorshipLabel,
  authorshipNote,
  BINDING_DESCRIPTIONS,
  BINDING_LABELS,
  bindingMeta,
  ORIGIN_LABELS,
} from '../lib/board-display';
import { type DraftItem, NARRATIVE_KIND } from '../lib/board-document';
import { BoardItemCitations } from './board-item-citations';
import { BoardItemEvidence, type MaterializationResult } from './board-item-evidence';

const GRID_SPAN: Record<number, string> = {
  1: 'lg:col-span-1',
  2: 'lg:col-span-2',
  3: 'lg:col-span-3',
  4: 'lg:col-span-4',
  5: 'lg:col-span-5',
  6: 'lg:col-span-6',
  7: 'lg:col-span-7',
  8: 'lg:col-span-8',
  9: 'lg:col-span-9',
  10: 'lg:col-span-10',
  11: 'lg:col-span-11',
  12: 'lg:col-span-12',
};

const ITEM_RENDER: Record<BoardMode, EvidenceRenderOptions> = {
  grid: {
    width: 560,
    height: EVIDENCE_CHART_HEIGHT_PX,
    locale: 'en-US',
    timeZone: DEFAULT_RENDER_TIME_ZONE,
    profile: RENDERER_PROFILE,
  },
  document: {
    width: 880,
    height: EVIDENCE_CHART_HEIGHT_PX,
    locale: 'en-US',
    timeZone: DEFAULT_RENDER_TIME_ZONE,
    profile: RENDERER_PROFILE,
  },
};

export type MoveDirection = 'up' | 'down';

export interface BoardItemCallbacks {
  onMove: (direction: MoveDirection) => void;
  onRemove: () => void;
  onCaption: (caption: string) => void;
  onBinding: (binding: BoardItemBinding) => void;
  onDetach: () => void;
  onRebind: (citations: BoardCitationWrite[]) => void;
}

type ItemProps = {
  item: DraftItem;
  items: readonly DraftItem[];
  index: number;
  mode: BoardMode;
  disabled: boolean;
  editable: boolean;
  result: MaterializationResult;
  callbacks: BoardItemCallbacks;
  registerControl: (direction: MoveDirection, node: HTMLButtonElement | null) => void;
};

function ItemBadges({ item }: { item: DraftItem }) {
  const shown = item.shown;
  return (
    <div className="flex flex-wrap gap-1">
      {shown ? (
        freshnessBadges(shown.freshness).map((badge) => (
          <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
        ))
      ) : (
        <Badge variant="outline">Not saved to this board yet</Badge>
      )}
      <StatusMetaBadge
        meta={bindingMeta(item.binding)}
        title={
          Object.hasOwn(BINDING_DESCRIPTIONS, item.binding)
            ? BINDING_DESCRIPTIONS[item.binding]
            : undefined
        }
      />
      {shown ? (
        <Badge variant="outline">
          {Object.hasOwn(ORIGIN_LABELS, shown.origin)
            ? ORIGIN_LABELS[shown.origin]
            : 'Origin unknown'}
        </Badge>
      ) : null}
      {item.kind === NARRATIVE_KIND && shown ? (
        <Badge variant="outline" title={authorshipNote(shown.author)}>
          {authorshipLabel(shown.authorship, shown.author)}
        </Badge>
      ) : null}
    </div>
  );
}

function ItemCitations({ item, items, disabled, editable, result, callbacks }: ItemProps) {
  if (item.kind !== NARRATIVE_KIND) return null;
  const citationStates: Record<string, CitationState> = Object.fromEntries(
    (item.shown?.citations ?? []).map((citation) => [citation.evidence_item_key, citation.state])
  );
  return (
    <BoardItemCitations
      item={item}
      items={items}
      materialization={result.data as ArtifactMaterializationRead | undefined}
      states={citationStates}
      disabled={disabled}
      editable={editable}
      onRebind={callbacks.onRebind}
    />
  );
}

function CaptionField({
  item,
  disabled,
  editable,
  callbacks,
  className,
}: Pick<ItemProps, 'item' | 'disabled' | 'editable' | 'callbacks'> & {
  className?: string;
}) {
  if (!editable) {
    return item.caption ? <p className={cn('text-sm', className)}>{item.caption}</p> : null;
  }
  return (
    <label className={cn('block text-sm', className)}>
      <span className="text-muted-foreground mb-1 block text-xs">Caption</span>
      <textarea
        className={textareaClass}
        rows={2}
        disabled={disabled}
        value={item.caption}
        onChange={(event) => callbacks.onCaption(event.target.value)}
      />
    </label>
  );
}

function ItemControls({
  item,
  items,
  index,
  disabled,
  editable,
  callbacks,
  registerControl,
}: ItemProps) {
  if (!editable) return null;
  return (
    <>
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Binding</span>
        <OptionSelect
          disabled={disabled}
          value={item.binding}
          onChange={callbacks.onBinding}
          options={(['current', 'pinned'] as const).map((binding) => ({
            value: binding,
            label: BINDING_LABELS[binding],
          }))}
        />
      </label>
      <div className="flex flex-wrap gap-2 sm:col-span-2">
        <Button
          ref={(node) => registerControl('up', node)}
          variant="outline"
          size="sm"
          disabled={disabled || index === 0}
          onClick={() => callbacks.onMove('up')}
        >
          Move up
        </Button>
        <Button
          ref={(node) => registerControl('down', node)}
          variant="outline"
          size="sm"
          disabled={disabled || index === items.length - 1}
          onClick={() => callbacks.onMove('down')}
        >
          Move down
        </Button>
        <Button variant="outline" size="sm" disabled={disabled} onClick={callbacks.onRemove}>
          Remove from board
        </Button>
        {item.shown?.origin === 'template' ? (
          <Button
            variant="outline"
            size="sm"
            disabled={disabled || item.detached}
            onClick={callbacks.onDetach}
          >
            {item.detached ? 'Detaches on save' : 'Detach from template'}
          </Button>
        ) : null}
      </div>
    </>
  );
}

function DocumentItem(props: ItemProps) {
  const { item, index, editable, result } = props;
  const narrative = item.kind === NARRATIVE_KIND;
  return (
    <article aria-label={`Board item ${index + 1}: ${item.title}`} className="space-y-3">
      {narrative ? (
        <h3 className="sr-only">{item.title}</h3>
      ) : (
        <h3 className="font-medium">
          <Link to="/artifacts/$id" params={{ id: item.artifactId }} className="hover:underline">
            {item.title}
          </Link>
        </h3>
      )}
      <BoardItemEvidence result={result} title={item.title} render={ITEM_RENDER.document} reading />
      {narrative ? null : <CaptionField {...props} />}
      <details className="text-sm">
        <summary className="text-muted-foreground cursor-pointer text-xs">
          {editable ? 'Item options' : 'Item details'}
        </summary>
        <div className="mt-3 space-y-3 border-l-2 pl-4">
          <ItemBadges item={item} />
          <ItemCitations {...props} />
          {narrative ? (
            <>
              <Link
                to="/artifacts/$id"
                params={{ id: item.artifactId }}
                className="block hover:underline"
              >
                Open {item.title}
              </Link>
              <CaptionField {...props} />
            </>
          ) : null}
          <ItemControls {...props} />
        </div>
      </details>
    </article>
  );
}

export function BoardItemCard(props: ItemProps) {
  const { item, index, mode, result } = props;
  if (mode === 'document') return <DocumentItem {...props} />;
  const span = GRID_SPAN[item.shown?.layout.column_span ?? 12];

  return (
    <article
      aria-label={`Board item ${index + 1}: ${item.title}`}
      className={cn('space-y-3 rounded-md border p-4', span)}
    >
      <header className="space-y-2">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-muted-foreground text-xs tabular-nums">{index + 1}</span>
          <h3 className="font-medium">
            <Link to="/artifacts/$id" params={{ id: item.artifactId }} className="hover:underline">
              {item.title}
            </Link>
          </h3>
          <span className="text-muted-foreground text-xs">
            {Object.hasOwn(KIND_LABELS, item.kind)
              ? KIND_LABELS[item.kind]
              : 'Unknown artifact kind'}
          </span>
        </div>
        <ItemBadges item={item} />
      </header>

      <BoardItemEvidence result={result} title={item.title} render={ITEM_RENDER.grid} />

      <ItemCitations {...props} />

      <div className="grid gap-3 sm:grid-cols-2">
        <CaptionField {...props} className="sm:col-span-2" />
        <ItemControls {...props} />
      </div>
    </article>
  );
}
