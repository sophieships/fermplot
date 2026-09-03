import type * as React from 'react';
import { cn } from '@/lib/utils';

/**
 * The gutter every workspace route sits in. `fill` makes it a flex column that claims the
 * shell's height and sets `data-fill`, which is what makes the shell take `h-svh`
 * (`workspace-app-shell.tsx`); a `min-h-0 flex-1` chain bounds nothing without that.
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
