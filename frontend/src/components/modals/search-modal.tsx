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

/**
 * Facet fields offered as filter jumps, in display order. Restricted to fields whose
 * facet key is also the `/runs?<key>=` param, because the href reuses the key verbatim:
 * `model_key` (read as `?model`) and `anomaly_profile` (`?anomaly`) would produce a link
 * that navigates happily and filters nothing — see `initialFilters` in
 * `features/runs/hooks/use-runs-filters.ts`.
 */
type FilterParam = Extract<
  keyof RunFacets,
  'program' | 'site' | 'organism' | 'product' | 'campaign'
>;
const FILTER_FIELDS: readonly FilterParam[] = [
  'program',
  'site',
  'organism',
  'product',
  'campaign',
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

/**
 * Non-selectable row: loading, error, and empty states all render through this. Marked
 * presentational because it lives inside `role="listbox"`, which owns only options.
 */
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
      role="presentation"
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

  // Unconditional, and keyed without the query text: the whole palette unmounts with the
  // dialog, so this runs once per open and the vocabulary stays fixed while the user
  // types. staleTime overrides the app-wide 5 minutes (lib/query-client.ts), which would
  // otherwise serve a cached list to a user who opened the palette to find a new run.
  const facetsQuery = useQuery({
    queryKey: ['palette', scopeKey, 'facets'],
    queryFn: ({ signal }) => runsAPI.facets(undefined, { signal }),
    staleTime: 0,
  });

  const runsData = runsQuery.data;
  const facetsData = facetsQuery.data;
  // Everything except the Runs section matches on the text as typed — recents, facet
  // buckets, and pages are all already in memory. Only Runs waits for the debounce, and
  // while it lags it is suppressed rather than shown against the previous query.
  const needle = query.trim().toLowerCase();
  const runsAreStale = needle !== debouncedQuery.toLowerCase();

  const { sections, items } = React.useMemo(() => {
    const built: Array<Omit<PaletteSection, 'items'> & { items: Omit<PaletteItem, 'index'>[] }> =
      [];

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

    if (needle.length > 0 && !runsAreStale && runsData) {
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
      const filterItems = FILTER_FIELDS.flatMap((field) =>
        facetsData.facets[field].buckets
          .map((bucket) => ({ value: String(bucket.value), count: bucket.count }))
          .filter((bucket) => bucket.value.toLowerCase().startsWith(needle))
          .map((bucket) => ({
            id: `filter:${field}:${bucket.value}`,
            label: `Filter runs by ${field}: ${bucket.value}`,
            href: `/runs?${field}=${encodeURIComponent(bucket.value)}`,
            hint: `${bucket.count} run${bucket.count === 1 ? '' : 's'}`,
            icon: IconFilter,
          }))
      ).slice(0, FILTER_RESULT_LIMIT);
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
  }, [facetsData, needle, recent, runsAreStale, runsData]);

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

  // isPending, not isFetching: react-query pauses a query it cannot run (offline) with
  // isFetching false and no data, and reading that as "settled" would let the palette
  // tell the user their run does not exist — the trap already documented in
  // features/dashboard/hooks/use-dashboard-data.ts. A pending debounce counts too.
  const isSearching = needle.length > 0 && (runsAreStale || runsQuery.isPending);

  return (
    <>
      <div className="flex items-center gap-2 border-b px-4 py-3 pr-12">
        <IconSearch className="text-muted-foreground h-4 w-4 shrink-0" />
        <Input
          aria-activedescendant={highlighted >= 0 ? optionDomId(highlighted) : undefined}
          aria-autocomplete="list"
          aria-controls="palette-results"
          aria-expanded={items.length > 0}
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
        {facetsQuery.isError && (
          <PaletteMessage tone="error">Filter suggestions are unavailable.</PaletteMessage>
        )}
        {sections.map((section) => (
          // A Fragment rather than a wrapper element: `role="listbox"` may only own
          // `option` children, so anything else in here has to be presentational.
          <React.Fragment key={section.id}>
            <p className="text-muted-foreground px-4 py-1 text-xs font-medium" role="presentation">
              {section.title}
            </p>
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
                // Focus stays on the input, which is what aria-activedescendant means;
                // without this every result would also be a Tab stop inside the dialog.
                tabIndex={-1}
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
        {/* One status row at most: an error must not be followed by a "no matches" line
            claiming the search ran and found nothing. */}
        {runsQuery.isError ? (
          <PaletteMessage tone="error">Run search failed. Try again.</PaletteMessage>
        ) : isSearching ? (
          <PaletteMessage>Searching…</PaletteMessage>
        ) : (
          items.length === 0 && (
            <PaletteMessage>
              {needle ? `No matches for “${query.trim()}”. ` : ''}
              Search matches run names and descriptions.
            </PaletteMessage>
          )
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
