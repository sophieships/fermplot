import { type ComponentType, lazy, type ReactElement, Suspense } from 'react';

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
