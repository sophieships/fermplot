'use client';

import Link from 'next/link';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { designSelectClass, designTextareaClass } from '@/features/experiments/lib/design-utils';
import { freshnessBadges, KIND_LABELS } from '@/features/artifacts/lib/artifact-display';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import {
  DEFAULT_RENDER_TIME_ZONE,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { RENDERER_PROFILE, type ArtifactMaterializationRead } from '@/lib/validation/artifacts.schema';
import type {
  BoardCitationWrite,
  BoardItemBinding,
  BoardMode,
  CitationState,
} from '@/lib/validation/boards.schema';
import { cn } from '@/lib/utils';
import {
  authorshipLabel,
  authorshipNote,
  BINDING_DESCRIPTIONS,
  BINDING_LABELS,
  ORIGIN_LABELS,
  bindingMeta,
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
    height: PANEL_CHART_HEIGHT_PX,
    locale: 'en-US',
    timeZone: DEFAULT_RENDER_TIME_ZONE,
    profile: RENDERER_PROFILE,
  },
  document: {
    width: 880,
    height: PANEL_CHART_HEIGHT_PX,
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

export function BoardItemCard({
  item,
  items,
  index,
  mode,
  disabled,
  result,
  callbacks,
  registerControl,
}: {
  item: DraftItem;
  items: readonly DraftItem[];
  index: number;
  mode: BoardMode;
  disabled: boolean;
  result: MaterializationResult;
  callbacks: BoardItemCallbacks;
  registerControl: (direction: MoveDirection, node: HTMLButtonElement | null) => void;
}) {
  const shown = item.shown;
  const narrative = item.kind === NARRATIVE_KIND;
  const citationStates: Record<string, CitationState> = Object.fromEntries(
    (shown?.citations ?? []).map((citation) => [citation.evidence_item_key, citation.state])
  );
  const span = mode === 'grid' ? GRID_SPAN[shown?.layout.column_span ?? 12] : '';

  return (
    <article
      aria-label={`Board item ${index + 1}: ${item.title}`}
      className={cn('space-y-3 rounded-md border p-4', span)}
    >
      <header className="space-y-2">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-muted-foreground text-xs tabular-nums">{index + 1}</span>
          <h3 className="font-medium">
            <Link href={`/artifacts/${item.artifactId}`} className="hover:underline">
              {item.title}
            </Link>
          </h3>
          <span className="text-muted-foreground text-xs">{KIND_LABELS[item.kind]}</span>
        </div>
        <div className="flex flex-wrap gap-1">
          {shown ? (
            freshnessBadges(shown.freshness).map((badge) => (
              <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
            ))
          ) : (
            <Badge variant="outline">Not saved to this board yet</Badge>
          )}
          <StatusMetaBadge meta={bindingMeta(item.binding)} title={BINDING_DESCRIPTIONS[item.binding]} />
          {shown ? <Badge variant="outline">{ORIGIN_LABELS[shown.origin]}</Badge> : null}
          {narrative && shown ? (
            <Badge variant="outline" title={authorshipNote(shown.author)}>
              {authorshipLabel(shown.authorship, shown.author)}
            </Badge>
          ) : null}
        </div>
        <p className="text-muted-foreground text-xs break-all">
          Shows materialization {item.shownMaterializationId}
        </p>
      </header>

      <BoardItemEvidence result={result} title={item.title} render={ITEM_RENDER[mode]} />

      {narrative ? (
        <BoardItemCitations
          item={item}
          items={items}
          materialization={result.data as ArtifactMaterializationRead | undefined}
          states={citationStates}
          disabled={disabled}
          onRebind={callbacks.onRebind}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm sm:col-span-2">
          <span className="text-muted-foreground mb-1 block text-xs">Caption</span>
          <textarea
            className={designTextareaClass}
            rows={2}
            disabled={disabled}
            value={item.caption}
            onChange={(event) => callbacks.onCaption(event.target.value)}
          />
        </label>
        <label className="block text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">Binding</span>
          <select
            className={designSelectClass}
            disabled={disabled}
            value={item.binding}
            onChange={(event) => callbacks.onBinding(event.target.value as BoardItemBinding)}
          >
            {(['current', 'pinned'] as const).map((binding) => (
              <option key={binding} value={binding}>
                {BINDING_LABELS[binding]}
              </option>
            ))}
          </select>
          <span className="text-muted-foreground mt-1 block text-xs">
            {BINDING_DESCRIPTIONS[item.binding]}
          </span>
        </label>
      </div>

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
        {shown?.origin === 'template' ? (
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
    </article>
  );
}
