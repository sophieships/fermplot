'use client';

import nextDynamic from 'next/dynamic';
import NextLink from 'next/link';
import {
  useParams as useNextParams,
  useRouter as useNextRouter,
  usePathname,
  useSearchParams,
} from 'next/navigation';
import type { ComponentProps, ComponentType, ReactElement } from 'react';

export { usePathname, useSearchParams };

export interface Router {
  push(href: string): void;
  replace(href: string): void;
}

export function useRouter(): Router {
  return useNextRouter();
}

export function useParams<T extends Record<string, string>>(): T {
  return useNextParams<T>();
}

type LinkProps = Omit<ComponentProps<'a'>, 'href'> & { href: string; prefetch?: false };

export function Link(props: LinkProps) {
  return <NextLink {...props} />;
}

export function dynamic<P extends object>(
  loader: () => Promise<ComponentType<P> | { default: ComponentType<P> }>,
  options: { loading: () => ReactElement }
): ComponentType<P> {
  return nextDynamic(loader, { ssr: false, loading: options.loading });
}
