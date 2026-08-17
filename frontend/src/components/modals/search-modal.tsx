'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconFilter,
  IconHistory,
  IconLayoutDashboard,
  IconRoute2,
  IconSearch,
  IconUpload,
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import * as React from 'react';
import { useDebounce } from 'use-debounce';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { cn } from '@/lib/utils';
import type { RunFacets } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

/** Runs pulled per query; the palette is a jump list, not the runs table. */
const RUN_RESULT_LIMIT = 8;
/** Facet actions shown at once, across every field. */
const FILTER_RESULT_LIMIT = 5;
const SEARCH_DEBOUNCE_MS = 250;
const RECENT_STORAGE_KEY = 'fermplot.palette.recent';
const RECENT_LIMIT = 5;

/**
 * Destinations the palette can jump to. Mirrors `app-sidebar.tsx`'s module-private
 * `data` — the sidebar renders nested groups and feature-flagged surfaces the palette
 * has no use for, so the two lists are kept side by side rather than shared.
 */
const PAGES: ReadonlyArray<{ label: string; href: string; icon: Icon }> = [
  { label: 'Dashboard', href: '/', icon: IconLayoutDashboard },
  { label: 'Runs', href: '/runs', icon: IconRoute2 },
  { label: 'Upload', href: '/upload', icon: IconUpload },
  { label: 'Analytics', href: '/analytics', icon: IconChartBar },
  { label: 'Compare', href: '/analytics/compare', icon: IconChartBar },
];

/** Facet fields the palette offers as filter jumps, in display order. */
const FILTER_FIELDS: ReadonlyArray<{ field: keyof RunFacets; label: string }> = [
  { field: 'program', label: 'program' },
  { field: 'site', label: 'site' },
  { field: 'organism', label: 'organism' },
  { field: 'product', label: 'product' },
  { field: 'campaign', label: 'campaign' },
];

interface RecentSelection {
  label: string;
  href: string;
}

interface PaletteItem extends RecentSelection {
  id: string;
  hint?: string;
  icon: Icon;
  /** Position in the flattened list; the roving highlight indexes on it. */
  index: number;
}

interface PaletteSection {
  id: string;
  title: string;
  items: PaletteItem[];
}

function isRecentSelection(value: unknown): value is RecentSelection {
  if (typeof value !== 'object' || value === null) return false;
  const entry = value as Partial<RecentSelection>;
  return typeof entry.label === 'string' && typeof entry.href === 'string';
}

/** Recent selections, newest first. Never throws: a corrupt entry just yields no history. */
function readRecentSelections(): RecentSelection[] {
  try {
    const raw = window.localStorage.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(isRecentSelection).slice(0, RECENT_LIMIT);
  } catch (error) {
    logError(error, { context: 'SearchModal.readRecentSelections' });
    return [];
  }
}

function rememberSelection(selection: RecentSelection): void {
  try {
    const previous = readRecentSelections().filter((entry) => entry.href !== selection.href);
    const next = [selection, ...previous].slice(0, RECENT_LIMIT);
    window.localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
  } catch (error) {
    logError(error, { context: 'SearchModal.rememberSelection' });
  }
}

function optionDomId(index: number): string {
  return `palette-option-${index}`;
}

/** Non-selectable row: loading, error, and empty states all render through this. */
function PaletteMessage({
  children,
  tone = 'muted',
}: {
  children: React.ReactNode;
  tone?: 'muted' | 'error';
}): React.ReactElement {
  return (
    <p
      className={cn(
        'px-4 py-2 text-sm',
        tone === 'error' ? 'text-destructive' : 'text-muted-foreground'
      )}
    >
      {children}
    </p>
  );
}

function CommandPalette({ onClose }: { onClose: () => void }): React.ReactElement {
  const router = useRouter();
  const { scopeKey } = useCurrentUser();
  const [query, setQuery] = React.useState('');
  const [activeIndex, setActiveIndex] = React.useState(0);
  const [debouncedQuery] = useDebounce(query.trim(), SEARCH_DEBOUNCE_MS);
  // Read once per open: a selection rewrites the list, and reordering it under the
  // user's cursor would move the row they are about to press Enter on.
  const [recent] = React.useState(readRecentSelections);

  const runsQuery = useQuery({
    queryKey: ['palette', scopeKey, 'runs', debouncedQuery],
    queryFn: ({ signal }) =>
      runsAPI.list({ search: debouncedQuery, limit: RUN_RESULT_LIMIT }, { signal }),
    enabled: debouncedQuery.length > 0,
  });

  // No `enabled` guard and no cached staleness: this component mounts with the dialog,
  // so the facet list is fetched once per open and stays fixed while the user types.
  const facetsQuery = useQuery({
    queryKey: ['palette', scopeKey, 'facets'],
    queryFn: ({ signal }) => runsAPI.facets(undefined, { signal }),
  });

  const runsData = runsQuery.data;
  const facetsData = facetsQuery.data;

  const { sections, items } = React.useMemo(() => {
    const built: Array<Omit<PaletteSection, 'items'> & { items: Omit<PaletteItem, 'index'>[] }> =
      [];
    const needle = debouncedQuery.toLowerCase();

    if (needle.length === 0 && recent.length > 0) {
      built.push({
        id: 'recent',
        title: 'Recent',
        items: recent.map((entry) => ({
          id: `recent:${entry.href}`,
          label: entry.label,
          href: entry.href,
          icon: IconHistory,
        })),
      });
    }

    if (needle.length > 0 && runsData) {
      const runItems = runsData.runs.map((run) => ({
        id: `run:${run.id}`,
        label: run.name,
        href: `/runs/${run.id}`,
        hint: [run.status, run.program, run.campaign].filter(Boolean).join(' · '),
        icon: IconRoute2,
      }));
      if (runItems.length > 0) built.push({ id: 'runs', title: 'Runs', items: runItems });
    }

    if (needle.length > 0 && facetsData) {
      const filterItems: Omit<PaletteItem, 'index'>[] = [];
      for (const { field, label } of FILTER_FIELDS) {
        for (const bucket of facetsData.facets[field].buckets) {
          if (filterItems.length >= FILTER_RESULT_LIMIT) break;
          if (typeof bucket.value !== 'string') continue;
          if (!bucket.value.toLowerCase().startsWith(needle)) continue;
          filterItems.push({
            id: `filter:${field}:${bucket.value}`,
            label: `Filter runs by ${label}: ${bucket.value}`,
            href: `/runs?${field}=${encodeURIComponent(bucket.value)}`,
            hint: `${bucket.count} run${bucket.count === 1 ? '' : 's'}`,
            icon: IconFilter,
          });
        }
      }
      if (filterItems.length > 0)
        built.push({ id: 'filters', title: 'Filters', items: filterItems });
    }

    const pageItems = PAGES.filter((page) => page.label.toLowerCase().includes(needle)).map(
      (page) => ({ id: `page:${page.href}`, label: page.label, href: page.href, icon: page.icon })
    );
    if (pageItems.length > 0) built.push({ id: 'pages', title: 'Pages', items: pageItems });

    let index = 0;
    const indexed = built.map((section) => ({
      ...section,
      items: section.items.map((item) => ({ ...item, index: index++ })),
    }));
    return { sections: indexed, items: indexed.flatMap((section) => section.items) };
  }, [debouncedQuery, facetsData, recent, runsData]);

  // Results can shrink while a request settles, so the stored index is clamped rather
  // than trusted; -1 means there is nothing to highlight.
  const highlighted = items.length > 0 ? Math.min(activeIndex, items.length - 1) : -1;

  React.useEffect(() => {
    if (highlighted < 0) return;
    document.getElementById(optionDomId(highlighted))?.scrollIntoView({ block: 'nearest' });
  }, [highlighted]);

  const select = React.useCallback(
    (item: PaletteItem) => {
      rememberSelection({ label: item.label, href: item.href });
      onClose();
      router.push(item.href);
    },
    [onClose, router]
  );

  // The global handler ignores keydown from inputs (`isInputElement`), so the palette
  // input owns ⌘K, Esc, and the roving highlight itself.
  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>): void => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (items.length === 0) return;
      const step = event.key === 'ArrowDown' ? 1 : items.length - 1;
      setActiveIndex((current) => (Math.min(current, items.length - 1) + step) % items.length);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      const item = items[highlighted];
      if (item) select(item);
    }
  };

  // Only the run request is tied to the query text; facets load quietly in the background.
  const isSearching = runsQuery.isFetching;

  return (
    <>
      <div className="flex items-center gap-2 border-b px-4 py-3 pr-12">
        <IconSearch className="text-muted-foreground h-4 w-4 shrink-0" />
        <Input
          aria-activedescendant={highlighted >= 0 ? optionDomId(highlighted) : undefined}
          aria-controls="palette-results"
          aria-expanded
          aria-label="Search runs, filters, and pages"
          className="h-6 border-0 p-0 shadow-none focus-visible:ring-0"
          onChange={(event) => {
            setQuery(event.target.value);
            setActiveIndex(0);
          }}
          onKeyDown={handleKeyDown}
          placeholder="Search runs, filters, and pages…"
          role="combobox"
          value={query}
        />
      </div>

      <div
        aria-label="Command palette results"
        className="max-h-80 overflow-y-auto py-2"
        id="palette-results"
        role="listbox"
      >
        {runsQuery.isError && (
          <PaletteMessage tone="error">Run search failed. Try again.</PaletteMessage>
        )}
        {facetsQuery.isError && (
          <PaletteMessage tone="error">Filter suggestions are unavailable.</PaletteMessage>
        )}
        {sections.map((section) => (
          // Options stay direct children of the listbox: a wrapper element would break
          // the owned-element relationship the roving highlight relies on.
          <React.Fragment key={section.id}>
            <p className="text-muted-foreground px-4 py-1 text-xs font-medium">{section.title}</p>
            {section.items.map((item) => (
              <button
                aria-selected={item.index === highlighted}
                className={cn(
                  'flex w-full items-center gap-2 px-4 py-2 text-left text-sm',
                  item.index === highlighted && 'bg-accent text-accent-foreground'
                )}
                id={optionDomId(item.index)}
                key={item.id}
                onClick={() => select(item)}
                onMouseMove={() => setActiveIndex(item.index)}
                role="option"
                type="button"
              >
                <item.icon className="text-muted-foreground h-4 w-4 shrink-0" />
                <span className="truncate">{item.label}</span>
                {item.hint && (
                  <span className="text-muted-foreground ml-auto shrink-0 truncate text-xs">
                    {item.hint}
                  </span>
                )}
              </button>
            ))}
          </React.Fragment>
        ))}
        {isSearching && <PaletteMessage>Searching…</PaletteMessage>}
        {!isSearching && items.length === 0 && (
          <PaletteMessage>
            {debouncedQuery ? `No matches for “${debouncedQuery}”. ` : ''}
            Search matches run names and descriptions.
          </PaletteMessage>
        )}
      </div>
    </>
  );
}

/** ⌘K command palette: jump to a run, a filtered run list, or a page. */
export function SearchModal(): React.ReactElement {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();
  const close = React.useCallback(() => closeModal('search'), [closeModal]);

  return (
    <Dialog open={isModalOpen('search')} onOpenChange={(open) => !open && close()}>
      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogHeader className="sr-only">
          <DialogTitle>Command palette</DialogTitle>
          <DialogDescription>
            Search runs, jump to a filtered run list, or open a page.
          </DialogDescription>
        </DialogHeader>
        <CommandPalette onClose={close} />
      </DialogContent>
    </Dialog>
  );
}
