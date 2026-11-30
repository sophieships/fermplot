import {
  useRouter as useRouterContext,
  useParams as useRouterParams,
  useRouterState,
} from '@tanstack/react-router';
import {
  type ComponentProps,
  type ComponentType,
  lazy,
  type ReactElement,
  Suspense,
  useMemo,
} from 'react';

export interface Router {
  push(href: string): void;
  replace(href: string): void;
}

export function useRouter(): Router {
  const router = useRouterContext();
  return useMemo(() => {
    const go = (href: string, replace: boolean) => {
      const current = new URL(router.history.location.href, window.location.origin);
      const target = new URL(href, current);
      if (target.origin !== current.origin) {
        window.location.assign(target.href);
        return;
      }
      void router.navigate({ href: target.pathname + target.search + target.hash, replace });
    };
    return { push: (href) => go(href, false), replace: (href) => go(href, true) };
  }, [router]);
}

export function usePathname(): string {
  return useRouterState({ select: (state) => state.location.pathname });
}

export function useSearchParams(): URLSearchParams {
  const search = useRouterState({ select: (state) => state.location.searchStr });
  return useMemo(() => new URLSearchParams(search), [search]);
}

export function useParams<T extends Record<string, string>>(): T {
  return useRouterParams({ strict: false }) as T;
}

type LinkProps = Omit<ComponentProps<'a'>, 'href'> & { href: string; prefetch?: false };

export function Link({ href, onClick, ...anchor }: LinkProps) {
  delete anchor.prefetch;
  const router = useRouter();
  return (
    <a
      {...anchor}
      href={href}
      onClick={(event) => {
        onClick?.(event);
        if (
          event.defaultPrevented ||
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey ||
          (anchor.target !== undefined && anchor.target !== '_self') ||
          anchor.download !== undefined
        ) {
          return;
        }
        event.preventDefault();
        router.push(href);
      }}
    />
  );
}

export function dynamic<P extends object>(
  loader: () => Promise<ComponentType<P> | { default: ComponentType<P> }>,
  options: { loading: () => ReactElement }
): ComponentType<P> {
  const Lazy = lazy(async () => {
    const loaded = await loader();
    return 'default' in loaded ? loaded : { default: loaded };
  });
  return function Dynamic(props: P) {
    return (
      <Suspense fallback={options.loading()}>
        <Lazy {...props} />
      </Suspense>
    );
  };
}
