'use client';

import { Link } from '@tanstack/react-router';
import { OptionSelect } from '@/components/option-select';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { freshnessBadges } from '@/features/artifacts/lib/artifact-display';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { CitationState } from '@/lib/api/endpoints/boards';
import {
  DEFAULT_RENDER_TIME_ZONE,
  EVIDENCE_CHART_HEIGHT_PX,
} from '@/lib/render/artifact-rendering';
import { textareaClass } from '@/lib/textarea-class';
import { cn } from '@/lib/utils';
import { RENDERER_PROFILE } from '@/lib/validation/artifacts.schema';
import type { BoardCitationWrite, BoardItemBinding } from '@/lib/validation/boards.schema';
import type { PublicationLayout } from '@/lib/validation/publication-layout.schema';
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

const ITEM_RENDER = {
  width: 880,
  height: EVIDENCE_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};

export type MoveDirection = 'up' | 'down';

export interface BoardItemCallbacks {
  onMove: (direction: MoveDirection) => void;
  onRemove: () => void;
  onCaption: (caption: string) => void;
  onLayout: (layout: PublicationLayout) => void;
  onBinding: (binding: BoardItemBinding) => void;
  onDetach: () => void;
  onRebind: (citations: BoardCitationWrite[]) => void;
}

type ItemProps = {
  className: string;
  item: DraftItem;
  items: readonly DraftItem[];
  index: number;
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
}: Pick<ItemProps, 'item' | 'disabled' | 'editable' | 'callbacks'>) {
  if (!editable) {
    return item.caption ? <p className="text-sm">{item.caption}</p> : null;
  }
  return (
    <label className="block text-sm">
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
      <label className="block text-sm">
        <span className="text-muted-foreground mb-1 block text-xs">Width</span>
        <OptionSelect
          aria-label="Width"
          disabled={disabled}
          value={item.layout.width}
          onChange={(width) => callbacks.onLayout({ ...item.layout, width })}
          options={[
            { value: 'full', label: 'Full width' },
            { value: 'half', label: 'Half width' },
          ]}
        />
      </label>
      <label className="flex items-center gap-2">
        <Checkbox
          checked={item.layout.page_break_before}
          disabled={disabled}
          onCheckedChange={(checked) =>
            callbacks.onLayout({ ...item.layout, page_break_before: checked === true })
          }
        />
        Page break before
      </label>
      <div className="flex flex-wrap gap-2">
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

export function BoardItemCard(props: ItemProps) {
  const { className, item, index, editable, result } = props;
  const narrative = item.kind === NARRATIVE_KIND;
  return (
    <article
      aria-label={`Board item ${index + 1}: ${item.title}`}
      className={cn('space-y-3', className)}
    >
      {narrative ? (
        <h3 className="sr-only">{item.title}</h3>
      ) : (
        <h3 className="font-medium">
          <Link to="/artifacts/$id" params={{ id: item.artifactId }} className="hover:underline">
            {item.title}
          </Link>
        </h3>
      )}
      <BoardItemEvidence result={result} title={item.title} render={ITEM_RENDER} reading />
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
