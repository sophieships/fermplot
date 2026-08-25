import type * as React from 'react';
import { cn } from '@/lib/utils';

/**
 * The gutter every workspace route sits in.
 *
 * Each page used to bring its own — `p-6` here, `p-4 md:p-8` there, `container mx-auto`
 * somewhere else — so the content edge moved by tens of pixels as you navigated, and the
 * `container` pages were narrower than the rest on a wide screen for no stated reason.
 * The values are the ones the run pages already used, which are the widest-tested.
 *
 * `fill` makes the container a flex column that claims the height the app shell gives it
 * (the shell's content box is `flex min-h-0 flex-1 flex-col`). A page uses it when it owns
 * its own scrolling — the run list scrolls its table and pins the pagination under it.
 * Without it the container grows with its content and the window scrolls, which is what
 * an ordinary page wants.
 *
 * `data-fill` is how the shell hears about it: a chain of `min-h-0 flex-1` boxes bounds
 * nothing unless something above it has a definite height, and the shell only takes one
 * (`h-svh`) when a page on screen says it will fill the space (`workspace-app-shell.tsx`).
 */
export function PageContainer({
  className,
  fill = false,
  ...props
}: React.ComponentProps<'div'> & { fill?: boolean }): React.ReactElement {
  return (
    <div
      data-slot="page-container"
      data-fill={fill ? 'true' : undefined}
      className={cn(
        'w-full min-w-0 px-4 py-6 lg:px-6 2xl:px-8',
        fill && 'flex min-h-0 flex-1 flex-col',
        className
      )}
      {...props}
    />
  );
}
