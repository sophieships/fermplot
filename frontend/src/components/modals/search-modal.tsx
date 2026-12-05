'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconFilter,
  IconFlask,
  IconHistory,
  IconLayoutDashboard,
  IconRoute2,
  IconSearch,
  IconUpload,
} from '@tabler/icons-react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import * as React from 'react';
import { useDebounce } from 'use-debounce';
import { z } from 'zod';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { LoadError } from '@/components/load-error';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { type RunFacets, runsAPI } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { logError } from '@/lib/error-utils';
import { readStoredJson, signedInStorageKey, writeStoredJson } from '@/lib/storage';
import { cn } from '@/lib/utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { SEARCH_SOURCES } from './search-sources';

const FILTER_RESULT_LIMIT = 5;
const SEARCH_DEBOUNCE_MS = 250;
const RECENT_LIMIT = 5;

// Not derived from app-sidebar's nav data, which hides feature-flagged surfaces. A new
// destination has to be added here by hand.
const PAGES: ReadonlyArray<{ label: string; href: string; icon: Icon }> = [
  { label: 'Dashboard', href: '/', icon: IconLayoutDashboard },
  { label: 'Experiments', href: '/experiments', icon: IconFlask },
  { label: 'Runs', href: '/runs', icon: IconRoute2 },
  { label: 'Upload', href: '/upload', icon: IconUpload },
  { label: 'Analytics', href: '/analytics', icon: IconChartBar },
  { label: 'Compare', href: '/analytics/compare', icon: IconChartBar },
];

// Only fields whose facet key is also the `/runs?<key>=` param: `model_key` (`?model`) and
// `anomaly_profile` (`?anomaly`) would link and filter nothing (use-runs-filters.ts).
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

// Stored history is hand-editable. `href` goes straight to `navigate`, so it must be an
// in-app path.
const RecentSelectionSchema = z.object({
  label: z.string().min(1),
  // `//host` and `/\host` are protocol-relative, and the URL parser strips tab/CR/LF
  // before deciding, so `/<tab>/host` is one too.
  href: z.string().regex(/^\/(?![\t\n\r]*[/\\])/, 'must be an in-app path'),
});
const RecentSelectionsSchema = z.array(RecentSelectionSchema);

type RecentSelection = z.infer<typeof RecentSelectionSchema>;

interface PaletteItem extends RecentSelection {
  id: string;
  hint?: string;
  icon: Icon;
  index: number;
}

interface PaletteSection {
  id: string;
  title: string;
  items: Omit<PaletteItem, 'index'>[];
}

/** Stored jump history, newest first; malformed storage yields none rather than throwing. */
function readRecentSelections(scopeKey: string): RecentSelection[] {
  const stored = readStoredJson(signedInStorageKey(scopeKey, 'palette.recent'));
  if (stored === null) return [];
  const parsed = RecentSelectionsSchema.safeParse(stored);
  if (!parsed.success) {
    logError(parsed.error, { context: 'SearchModal.readRecentSelections' });
    return [];
  }
  return parsed.data.slice(0, RECENT_LIMIT);
}

function rememberSelection(scopeKey: string, selection: RecentSelection): void {
  const previous = readRecentSelections(scopeKey).filter((entry) => entry.href !== selection.href);
  writeStoredJson(
    signedInStorageKey(scopeKey, 'palette.recent'),
    [selection, ...previous].slice(0, RECENT_LIMIT)
  );
}

function optionDomId(index: number): string {
  return `palette-option-${index}`;
}

function PaletteMessage({ children }: { children: React.ReactNode }): React.ReactElement {
  return <p className="text-muted-foreground px-4 py-2 text-sm">{children}</p>;
}

function CommandPalette({ onClose }: { onClose: () => void }): React.ReactElement {
  const navigate = useNavigate();
  const { scopeKey } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const [query, setQuery] = React.useState('');
  const [activeId, setActiveId] = React.useState<string | null>(null);
  const [debouncedQuery] = useDebounce(query.trim(), SEARCH_DEBOUNCE_MS);
  const [recent] = React.useState(() => readRecentSelections(scopeKey));

  const sources = SEARCH_SOURCES.filter(
    ({ capability }) => !capability || capabilities.enabled(capability)
  );
  const recordQueries = useQueries({
    queries: sources.map((source) => ({
      queryKey: ['palette', scopeKey, source.id, debouncedQuery],
      queryFn: ({ signal }: { signal: AbortSignal }) => source.list(debouncedQuery, signal),
      enabled: debouncedQuery.length > 0,
      staleTime: 0,
    })),
  });

  const facetsQuery = useQuery({
    queryKey: ['palette', scopeKey, 'facets'],
    queryFn: ({ signal }) => runsAPI.facets(undefined, { signal }),
    staleTime: 0,
  });

  const facetsData = facetsQuery.data;
  const needle = query.trim().toLowerCase();
  const isDebouncing = needle !== debouncedQuery.toLowerCase();
  const showRecords = needle.length > 0 && !isDebouncing;
  const groups: PaletteSection[] = [];

  if (needle.length === 0 && recent.length > 0) {
    groups.push({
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

  if (showRecords) {
    sources.forEach(({ id, title, icon }, index) => {
      const hits = recordQueries[index].data;
      if (hits?.length) {
        groups.push({
          id,
          title,
          items: hits.map((hit) => ({ ...hit, id: `${id}:${hit.id}`, icon })),
        });
      }
    });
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
          hint: countLabel(bucket.count, 'run'),
          icon: IconFilter,
        }))
    ).slice(0, FILTER_RESULT_LIMIT);
    if (filterItems.length > 0)
      groups.push({ id: 'filters', title: 'Filters', items: filterItems });
  }

  const pageItems = PAGES.filter((page) => page.label.toLowerCase().includes(needle)).map(
    (page) => ({ id: `page:${page.href}`, label: page.label, href: page.href, icon: page.icon })
  );
  if (pageItems.length > 0) groups.push({ id: 'pages', title: 'Pages', items: pageItems });

  let index = 0;
  const sections = groups.map((section) => ({
    ...section,
    items: section.items.map((item) => ({ ...item, index: index++ })),
  }));
  const items = sections.flatMap((section) => section.items);
  const highlighted = items.length
    ? Math.max(
        0,
        items.findIndex(({ id }) => id === activeId)
      )
    : -1;

  React.useEffect(() => {
    if (highlighted < 0) return;
    document.getElementById(optionDomId(highlighted))?.scrollIntoView({ block: 'nearest' });
  }, [highlighted]);

  const select = React.useCallback(
    (item: PaletteItem) => {
      rememberSelection(scopeKey, { label: item.label, href: item.href });
      onClose();
      void navigate({ href: item.href });
    },
    [navigate, onClose, scopeKey]
  );

  // ⌘K is re-bound here: the global handler skips keydown from inputs (`isInputElement`).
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
      setActiveId(items[(highlighted + step) % items.length].id);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      const item = items[highlighted];
      if (item) select(item);
    }
  };

  // Offline queries can be pending with isFetching false.
  const isSearching =
    needle.length > 0 &&
    (isDebouncing ||
      capabilities.isLoading ||
      facetsQuery.isPending ||
      recordQueries.some((result) => result.isPending));
  const failedSearches = showRecords ? recordQueries.filter((result) => result.isError) : [];
  const searchError = failedSearches[0]?.error;

  return (
    <>
      <div className="flex items-center gap-2 border-b px-4 py-3 pr-12">
        <IconSearch className="text-muted-foreground h-4 w-4 shrink-0" />
        <Input
          aria-activedescendant={highlighted >= 0 ? optionDomId(highlighted) : undefined}
          aria-autocomplete="list"
          aria-controls="palette-results"
          aria-expanded={items.length > 0}
          aria-label="Search records and pages"
          maxLength={255}
          onChange={(event) => {
            setQuery(event.target.value);
            setActiveId(null);
          }}
          onKeyDown={handleKeyDown}
          placeholder="Search records and pages…"
          role="combobox"
          value={query}
        />
      </div>

      {/* min-h-56: the dialog is centred, so a list growing from one row to four moved the
          panel while the user was typing. */}
      <div className="max-h-80 min-h-56 overflow-y-auto py-2">
        {facetsQuery.isError && (
          <div className="px-4 py-2">
            <LoadError error={facetsQuery.error} onRetry={() => void facetsQuery.refetch()} />
          </div>
        )}
        {/* Status rows stay outside the listbox so it holds only options. At most one renders,
            so an error is never followed by "no matches". */}
        {searchError ? (
          <div className="px-4 py-2">
            <LoadError
              error={searchError}
              onRetry={() => failedSearches.forEach((result) => void result.refetch())}
            />
          </div>
        ) : isSearching ? (
          <PaletteMessage>Searching…</PaletteMessage>
        ) : (
          items.length === 0 &&
          !facetsQuery.isError && (
            <PaletteMessage>{`No matches for “${query.trim()}”.`}</PaletteMessage>
          )
        )}
        <div aria-label="Command palette results" id="palette-results" role="listbox">
          {sections.map((section) => (
            <div aria-label={section.title} key={section.id} role="group">
              <p aria-hidden="true" className="text-muted-foreground px-4 py-1 text-xs font-medium">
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
                  onMouseMove={() => setActiveId(item.id)}
                  role="option"
                  // Without this every result is also a Tab stop inside the dialog.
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
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

/** ⌘K / Ctrl+K command palette for records, run filters, and pages. */
export function SearchModal(): React.ReactElement {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();
  const close = React.useCallback(() => closeModal('search'), [closeModal]);

  return (
    <Dialog open={isModalOpen('search')} onOpenChange={(open) => !open && close()}>
      <DialogContent variant="flush" className="overflow-hidden sm:max-w-xl">
        <DialogHeader className="sr-only">
          <DialogTitle>Command palette</DialogTitle>
          <DialogDescription>Search records, run filters, and pages.</DialogDescription>
        </DialogHeader>
        <CommandPalette onClose={close} />
      </DialogContent>
    </Dialog>
  );
}
