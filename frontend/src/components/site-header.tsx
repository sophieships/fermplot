'use client';

import { IconSearch } from '@tabler/icons-react';
import { usePathname } from 'next/navigation';
import { useBreadcrumbTitleOverride } from '@/components/breadcrumb-title-provider';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { ThemeToggleButton } from '@/components/theme-toggle';
import { Button } from '@/components/ui/button';
import { Separator } from '@/components/ui/separator';
import { SidebarTrigger } from '@/components/ui/sidebar';
import { formatShortcutKey } from '@/lib/keyboard-shortcuts';

const ID_SEGMENT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^\d+$/i;

/**
 * Build the header title from the route.
 *
 * The old version lower-cased everything after the first character and replaced only the
 * first hyphen, so `/analytics/compare` read "Analytics/compare" and `/data-library/metrics`
 * read "Data library/metrics". Record ids are dropped because they are opaque, and the raw
 * UUID also came out mangled: the hyphen replacement turned `4f7587a0-8f7c-…` into
 * `4f7587a0 8f7c-…`.
 *
 * `resolvedIdLabel` is the human name a page has published for the record its URL ends in --
 * the run's name on `/runs/<id>`, see `usePublishBreadcrumbTitle`. It is appended only when
 * an id segment was actually dropped, so a page that publishes a title on a route without
 * one cannot double up its own crumb.
 *
 * Segments are title-cased word by word and the sidebar labels are written to match: a
 * header reading "Access Requests" over a nav reading "Access requests" is exactly the
 * drift this function exists to remove.
 */
export function pageTitleFromPathname(pathname: string, resolvedIdLabel?: string | null): string {
  const parts = pathname.split('/').filter(Boolean);
  const segments = parts
    .filter((segment) => !ID_SEGMENT.test(segment))
    .map((segment) =>
      segment
        .split('-')
        .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
        .join(' ')
    );

  const droppedAnId = parts.length > segments.length;
  const label = resolvedIdLabel?.trim();
  if (droppedAnId && label) segments.push(label);

  if (segments.length === 0) return 'Dashboard';
  return segments.join(' / ');
}

export function SiteHeader(): React.ReactElement {
  const pathname = usePathname();
  const { isMac, openModal } = useKeyboardShortcuts();
  const resolvedIdLabel = useBreadcrumbTitleOverride();
  const pageTitle = pageTitleFromPathname(pathname, resolvedIdLabel);

  return (
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full min-w-0 items-center gap-1 px-4 py-2 lg:gap-2 lg:px-6 2xl:px-8">
        <SidebarTrigger className="-ml-1" />
        <Separator orientation="vertical" className="mx-2 data-[orientation=vertical]:h-4" />
        {/* A resolved run name can be long, so the title truncates rather than pushing the
            search trigger and the theme toggle off the right edge. */}
        <span className="min-w-0 truncate font-semibold">{pageTitle}</span>
        <div className="flex-1" />
        <Button
          variant="outline"
          size="sm"
          className="text-muted-foreground shrink-0 gap-2 font-normal"
          onClick={() => openModal('search')}
        >
          <IconSearch className="h-4 w-4" />
          <span className="hidden sm:inline">Search…</span>
          <kbd className="pointer-events-none hidden h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium sm:inline-flex">
            {formatShortcutKey('k', isMac)}
          </kbd>
        </Button>
        <ThemeToggleButton />
      </div>
    </header>
  );
}
