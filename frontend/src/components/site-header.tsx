import { IconSearch } from '@tabler/icons-react';
import { Link, useLocation } from '@tanstack/react-router';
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

/** The app's single breadcrumb trail. */
function HeaderBreadcrumbs(): React.ReactElement {
  const pathname = useLocation({ select: (location) => location.pathname });
  const resolvedIdLabel = useBreadcrumbTitleOverride();
  const crumbs = buildBreadcrumbs(pathname, resolvedIdLabel);

  return (
    <Breadcrumb className="min-w-0">
      <BreadcrumbList className="flex-nowrap">
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <Fragment key={crumb.href ?? crumb.label}>
              <BreadcrumbItem className={isLast ? 'min-w-0 flex-1' : 'shrink-0'}>
                {isLast ? (
                  <BreadcrumbPage truncate>{crumb.label}</BreadcrumbPage>
                ) : crumb.href ? (
                  <BreadcrumbLink asChild className="whitespace-nowrap">
                    <Link to={crumb.href} activeOptions={{ exact: true }}>
                      {crumb.label}
                    </Link>
                  </BreadcrumbLink>
                ) : (
                  <span className="whitespace-nowrap">{crumb.label}</span>
                )}
              </BreadcrumbItem>
              {isLast ? null : <BreadcrumbSeparator className="shrink-0" />}
            </Fragment>
          );
        })}
      </BreadcrumbList>
    </Breadcrumb>
  );
}

export function SiteHeader(): React.ReactElement {
  const { isMac, openModal, preloadModal } = useKeyboardShortcuts();

  return (
    // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full min-w-0 items-center gap-1 px-4 py-2 lg:gap-2 lg:px-6 2xl:px-8">
        <SidebarTrigger className="-ml-1" />
        <Separator orientation="vertical" className="mx-2 data-[orientation=vertical]:h-4" />
        <HeaderBreadcrumbs />
        <div className="flex-1" />
        <Button
          variant="picker"
          size="sm"
          className="shrink-0"
          onMouseEnter={() => preloadModal('search')}
          onFocus={() => preloadModal('search')}
          onClick={() => openModal('search')}
        >
          <IconSearch className="h-4 w-4" />
          <span className="hidden sm:inline">Search…</span>
          {/* eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160) */}
          <kbd className="pointer-events-none hidden h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium sm:inline-flex">
            {formatShortcutKey('k', isMac)}
          </kbd>
        </Button>
        <ThemeToggleButton />
      </div>
    </header>
  );
}
