'use client';

import { IconSearch } from '@tabler/icons-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Fragment } from 'react';
import { useBreadcrumbTitleOverride } from '@/components/breadcrumb-title-provider';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { ThemeToggleButton } from '@/components/theme-toggle';
import { Button } from '@/components/ui/button';
import { Separator } from '@/components/ui/separator';
import { SidebarTrigger } from '@/components/ui/sidebar';
import { breadcrumbSegments } from '@/lib/breadcrumbs';
import { formatShortcutKey } from '@/lib/keyboard-shortcuts';

export function SiteHeader(): React.ReactElement {
  const pathname = usePathname();
  const { isMac, openModal } = useKeyboardShortcuts();
  const overrideTitle = useBreadcrumbTitleOverride();
  const segments = breadcrumbSegments(pathname, overrideTitle);

  return (
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full min-w-0 items-center gap-1 px-4 py-2 lg:gap-2 lg:px-6 2xl:px-8">
        <SidebarTrigger className="-ml-1" />
        <Separator orientation="vertical" className="mx-2 data-[orientation=vertical]:h-4" />
        <nav aria-label="Breadcrumb" className="min-w-0">
          {/* The separator carries its own spaces rather than a flex gap, so the trail
                reads "Runs / Fed-batch 12" when copied or announced, not "Runs/Fed-batch 12". */}
          <ol className="flex min-w-0 items-center text-sm">
            {segments.map((segment, index) => {
              const isLast = index === segments.length - 1;
              return (
                <Fragment key={`${segment.label}-${index}`}>
                  {index > 0 && (
                    <li
                      aria-hidden="true"
                      className="text-muted-foreground shrink-0 whitespace-pre select-none"
                    >
                      {' / '}
                    </li>
                  )}
                  <li className="min-w-0">
                    {segment.href ? (
                      <Link
                        href={segment.href}
                        className="text-muted-foreground hover:text-foreground block truncate"
                      >
                        {segment.label}
                      </Link>
                    ) : (
                      <span
                        aria-current={isLast ? 'page' : undefined}
                        className={
                          isLast ? 'block truncate font-semibold' : 'text-muted-foreground truncate'
                        }
                      >
                        {segment.label}
                      </span>
                    )}
                  </li>
                </Fragment>
              );
            })}
          </ol>
        </nav>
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
