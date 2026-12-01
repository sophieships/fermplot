import { useLayoutEffect } from 'react';
import { usePathname, useSearchParams } from '@/lib/navigation';

export interface ObservedRoute {
  pathname: string;
  href: string;
}

export function RouteObserver({
  onChange,
  routeRef,
}: {
  onChange: (href: string) => void;
  routeRef: { current: ObservedRoute };
}) {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const href = searchParams.size > 0 ? `${pathname}?${searchParams.toString()}` : pathname;

  useLayoutEffect(() => {
    routeRef.current = { pathname, href };
    onChange(href);
  }, [href, onChange, pathname, routeRef]);

  return null;
}
