'use client';

import { type Icon, IconCheck, IconSearch } from '@tabler/icons-react';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { CheckboxGlyph } from '@/components/ui/checkbox';
import { cn } from '@/lib/utils';

/** One selectable row. `group` is the heading it files under. */
export interface PickerItem {
  id: string;
  label: string;
  group?: string;
  icon?: Icon;
  /** Right-aligned mono note — a unit in the metric picker. */
  note?: string;
  /** Right-aligned plain note, for a type word like "text" or "list". */
  hint?: string;
  /** Extra words the search box matches, beyond the label. */
  keywords?: string;
  selected?: boolean;
  /** Offered but refused, with the sentence that says why. */
  disabledReason?: string;
}

interface PickerListProps {
  items: readonly PickerItem[];
  onSelect: (id: string) => void;
  placeholder: string;
  /** Sentence under the list explaining what selecting does. */
  footnote?: string;
  /** Rendered instead of the list when nothing matches. */
  emptyLabel?: string;
  /** Accessible name for the search box; the visible label is the placeholder. */
  searchLabel: string;
  /**
   * Rows are checkboxes: selecting one turns it on, selecting it again turns it off, and
   * the list stays open through both. The caller keeps the popover open to match.
   */
  multiple?: boolean;
  className?: string;
}

/**
 * The searchable, grouped list every "+ Filter" and "Add column" step is made of.
 *
 * A `combobox`/`listbox` pair driven from one search input, rather than cmdk: the product
 * needs three of these (filter attribute, filter value, metric column) and adding a
 * command-palette dependency to get a filtered list with arrow keys is a dependency for
 * one behaviour that is thirty lines. Focus never leaves the input, so typing and arrowing
 * are the same gesture and the popover's own focus trap stays simple.
 */
export function PickerList({
  items,
  onSelect,
  placeholder,
  footnote,
  emptyLabel = 'Nothing matches.',
  searchLabel,
  multiple = false,
  className,
}: PickerListProps) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const listId = useId();
  const listRef = useRef<HTMLDivElement>(null);

  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return [...items];
    return items.filter((item) =>
      `${item.label} ${item.keywords ?? ''}`.toLowerCase().includes(needle)
    );
  }, [items, query]);

  // A shrinking list must not leave the highlight past its end, where Enter would select
  // nothing and the reader would think the key was dead.
  useEffect(() => {
    setActiveIndex((index) => (index < matches.length ? index : 0));
  }, [matches.length]);

  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
  }, []);

  const move = (delta: number) => {
    if (matches.length === 0) return;
    setActiveIndex((index) => (index + delta + matches.length) % matches.length);
  };

  const groups: { label?: string; items: PickerItem[] }[] = [];
  for (const item of matches) {
    const last = groups.at(-1);
    if (last && last.label === item.group) last.items.push(item);
    else groups.push({ label: item.group, items: [item] });
  }

  let flatIndex = -1;

  return (
    <div className={cn('flex flex-col', className)}>
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <IconSearch aria-hidden="true" className="text-muted-foreground size-4 shrink-0" />
        <input
          // Focus lands in the search box because the popover opened for it.
          autoFocus
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-label={searchLabel}
          value={query}
          placeholder={placeholder}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown') {
              event.preventDefault();
              move(1);
            } else if (event.key === 'ArrowUp') {
              event.preventDefault();
              move(-1);
            } else if (event.key === 'Enter') {
              const item = matches[activeIndex];
              if (item) {
                event.preventDefault();
                if (!item.disabledReason) onSelect(item.id);
              }
            }
          }}
          className="placeholder:text-muted-foreground h-7 w-full bg-transparent text-sm outline-none"
        />
      </div>
      <div id={listId} ref={listRef} role="listbox" className="max-h-72 overflow-y-auto py-1">
        {matches.length === 0 ? (
          <p className="text-muted-foreground px-3 py-4 text-center text-xs">{emptyLabel}</p>
        ) : (
          groups.map((group) => (
            <div key={group.label ?? '_'}>
              {group.label ? (
                <p className="text-muted-foreground px-3 pt-2 pb-1 text-xs font-medium">
                  {group.label}
                </p>
              ) : null}
              {group.items.map((item) => {
                flatIndex += 1;
                const index = flatIndex;
                const ItemIcon = item.icon;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={multiple ? Boolean(item.selected) : index === activeIndex}
                    // `aria-disabled`, not `disabled`: a disabled button leaves the
                    // accessibility tree, and an option that vanishes from its listbox is
                    // a row the reader can see and a screen reader cannot count.
                    aria-disabled={item.disabledReason ? true : undefined}
                    title={item.disabledReason}
                    data-active={index === activeIndex}
                    onMouseMove={() => setActiveIndex(index)}
                    onClick={() => {
                      if (!item.disabledReason) onSelect(item.id);
                    }}
                    className={cn(
                      'flex h-7 w-full items-center gap-2 px-3 text-left text-sm transition-colors',
                      index === activeIndex && 'bg-accent text-accent-foreground',
                      item.disabledReason && 'cursor-not-allowed opacity-50'
                    )}
                  >
                    {multiple ? <CheckboxGlyph checked={Boolean(item.selected)} /> : null}
                    {ItemIcon ? (
                      <ItemIcon aria-hidden="true" className="text-muted-foreground size-3.5" />
                    ) : null}
                    <span className="truncate">{item.label}</span>
                    {item.note ? (
                      <span className="text-muted-foreground ml-auto font-mono text-xs">
                        {item.note}
                      </span>
                    ) : null}
                    {item.hint ? (
                      <span className="text-muted-foreground ml-auto text-xs">{item.hint}</span>
                    ) : null}
                    {/* A single-select list has no box, so a chosen row is marked where it
                        ends. A multi-select one already says so in its checkbox. */}
                    {item.selected && !multiple ? (
                      <IconCheck
                        aria-hidden="true"
                        className={cn('text-primary size-3.5', item.note || item.hint || 'ml-auto')}
                      />
                    ) : null}
                  </button>
                );
              })}
            </div>
          ))
        )}
      </div>
      {footnote ? (
        <p className="text-muted-foreground border-t px-3 py-2 text-xs">{footnote}</p>
      ) : null}
    </div>
  );
}
