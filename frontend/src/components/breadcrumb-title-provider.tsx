'use client';

import { usePathname } from 'next/navigation';
import * as React from 'react';

/**
 * A page-supplied label for the deepest header-breadcrumb segment.
 *
 * The header derives its trail from the pathname, which is the right default everywhere
 * except the routes whose last segment is an opaque id — `/runs/<uuid>` above all. Those
 * pages already resolve a human name for their own in-page breadcrumb, so rather than
 * re-fetching it in the header they publish it here.
 *
 * The pathname that set the title is stored with it: a stale title from the page being
 * navigated away from must never label the page being navigated to.
 */
interface BreadcrumbTitleEntry {
  pathname: string;
  title: string;
}

interface BreadcrumbTitleContextValue {
  entry: BreadcrumbTitleEntry | null;
  publish: (entry: BreadcrumbTitleEntry | null) => void;
}

const BreadcrumbTitleContext = React.createContext<BreadcrumbTitleContextValue | null>(null);

export function BreadcrumbTitleProvider({
  children,
}: {
  children: React.ReactNode;
}): React.ReactElement {
  const [entry, setEntry] = React.useState<BreadcrumbTitleEntry | null>(null);
  const value = React.useMemo<BreadcrumbTitleContextValue>(
    () => ({ entry, publish: setEntry }),
    [entry]
  );

  return (
    <BreadcrumbTitleContext.Provider value={value}>{children}</BreadcrumbTitleContext.Provider>
  );
}

/**
 * The title the current page published, or null.
 *
 * Scoped to the current pathname on read as well as on write, so a page that unmounts
 * without clearing (a hard error, a Suspense fallback swapping in) cannot leave its name
 * on someone else's trail.
 */
export function useBreadcrumbTitleOverride(): string | null {
  const pathname = usePathname();
  const context = React.useContext(BreadcrumbTitleContext);
  if (!context?.entry) return null;
  return context.entry.pathname === pathname ? context.entry.title : null;
}

/**
 * Publish `title` as the header breadcrumb's last segment for as long as this page is
 * mounted. Pass null while the name is still loading — the header then falls back to the
 * pathname-derived label rather than flashing an empty crumb.
 *
 * A no-op outside the provider, so a page using it can still be unit-tested in isolation.
 */
export function usePublishBreadcrumbTitle(title: string | null | undefined): void {
  const pathname = usePathname();
  const context = React.useContext(BreadcrumbTitleContext);
  const publish = context?.publish;

  React.useEffect(() => {
    if (!publish) return;
    const trimmed = title?.trim();
    if (!trimmed) return;
    publish({ pathname, title: trimmed });
    return () => publish(null);
  }, [pathname, publish, title]);
}
