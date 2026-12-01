'use client';

import { useLocation } from '@tanstack/react-router';
import * as React from 'react';

function usePathname(): string {
  return useLocation({ select: (location) => location.pathname });
}

// The pathname is stored with the title, so a stale title never labels the next page.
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

/** The title the current page published, or null; scoped to the current pathname. */
export function useBreadcrumbTitleOverride(): string | null {
  const pathname = usePathname();
  const context = React.useContext(BreadcrumbTitleContext);
  if (!context?.entry) return null;
  return context.entry.pathname === pathname ? context.entry.title : null;
}

/**
 * Publish `title` as the header breadcrumb's last segment while mounted; pass null while
 * it loads. A no-op outside the provider.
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
