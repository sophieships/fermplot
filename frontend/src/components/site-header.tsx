'use client';

import { IconSearch } from '@tabler/icons-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Fragment } from 'react';
import { useBreadcrumbTitleOverride } from '@/components/breadcrumb-title-provider';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { ThemeToggleButton } from '@/components/theme-toggle';
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb';
import { Button } from '@/components/ui/button';
import { Separator } from '@/components/ui/separator';
import { SidebarTrigger } from '@/components/ui/sidebar';
import { buildBreadcrumbs } from '@/lib/breadcrumbs';
import { formatShortcutKey } from '@/lib/keyboard-shortcuts';

/**
 * The route's trail. The single breadcrumb in the app — a page that needs one renders
 * nothing of its own, or the reader gets two answers to the same question.
 */
function HeaderBreadcrumbs(): React.ReactElement {
  const pathname = usePathname();
  const resolvedIdLabel = useBreadcrumbTitleOverride();
  const crumbs = buildBreadcrumbs(pathname, resolvedIdLabel);

  return (
    <Breadcrumb className="min-w-0">
      {/* No wrapping: the header is a fixed height, so a long run name truncates on the
          last crumb instead of pushing the search trigger off the right edge. */}
      <BreadcrumbList className="flex-nowrap sm:gap-2">
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <Fragment key={crumb.href ?? crumb.label}>
              <BreadcrumbItem className="min-w-0">
                {isLast ? (
                  <BreadcrumbPage className="truncate font-medium">{crumb.label}</BreadcrumbPage>
                ) : crumb.href ? (
                  <BreadcrumbLink asChild className="whitespace-nowrap">
                    <Link href={crumb.href}>{crumb.label}</Link>
                  </BreadcrumbLink>
                ) : (
                  <span className="whitespace-nowrap">{crumb.label}</span>
                )}
              </BreadcrumbItem>
              {isLast ? null : <BreadcrumbSeparator />}
            </Fragment>
          );
        })}
      </BreadcrumbList>
    </Breadcrumb>
  );
}

export function SiteHeader(): React.ReactElement {
  const { isMac, openModal } = useKeyboardShortcuts();

  return (
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full min-w-0 items-center gap-1 px-4 py-2 lg:gap-2 lg:px-6 2xl:px-8">
        <SidebarTrigger className="-ml-1" />
        <Separator orientation="vertical" className="mx-2 data-[orientation=vertical]:h-4" />
        <HeaderBreadcrumbs />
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
