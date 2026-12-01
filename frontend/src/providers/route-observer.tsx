import { useLocation } from '@tanstack/react-router';
import { useLayoutEffect } from 'react';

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
  const pathname = useLocation({ select: (location) => location.pathname });
  const href = useLocation({ select: (location) => location.pathname + location.searchStr });

  useLayoutEffect(() => {
    routeRef.current = { pathname, href };
    onChange(href);
  }, [href, onChange, pathname, routeRef]);

  return null;
}
