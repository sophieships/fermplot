'use client';

import { IconSearch } from '@tabler/icons-react';
import { usePathname } from 'next/navigation';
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
 * The old version lower-cased everything after the first character and replaced
 * only the first hyphen, so `/analytics/compare` read "Analytics/compare" and
 * `/data-library/metrics` read "Data library/metrics". Record ids are dropped
 * because the page that owns them prints a real breadcrumb of its own.
 */
export function pageTitleFromPathname(pathname: string): string {
  const segments = pathname
    .split('/')
    .filter(Boolean)
    .filter((segment) => !ID_SEGMENT.test(segment));
  if (segments.length === 0) return 'Dashboard';
  return segments
    .map((segment) =>
      segment
        .split('-')
        .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
        .join(' ')
    )
    .join(' / ');
}

export function SiteHeader(): React.ReactElement {
  const pathname = usePathname();
  const { isMac, openModal } = useKeyboardShortcuts();
  const pageTitle = pageTitleFromPathname(pathname);

  return (
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full items-center gap-1 px-4 lg:px-6 2xl:px-8 lg:gap-2">
        <SidebarTrigger className="-ml-1" />
        <Separator orientation="vertical" className="mx-2 data-[orientation=vertical]:h-4" />
        <span className="font-semibold">{pageTitle}</span>
        <div className="flex-1" />
        <Button
          variant="outline"
          size="sm"
          className="text-muted-foreground gap-2 font-normal"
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
